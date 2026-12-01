;; spfy_rate_core.lsp -- Speechify \!rpN time-scaling for Audacity Nyquist.
;;
;; Port of spfy_ratefx.c's generalised walk (SWIttsWsola's time-scaled body
;; run over the selection as one span) plus the streaming plosive detector
;; whose trees live in the generated rfx_model.lsp. Everything streams: input
;; through snd-fetch-array into a sliding window, output through one
;; snd-fromarraystream object per channel, so memory stays bounded at any
;; selection length.

(setf *rfx-ring* 1024)
(setf *rfx-blk* 4096)
(setf *rfx-env-blk* 256)

(defun rfx-round (x) (truncate (+ x 0.5)))

;; ---------------------------------------------------------------- geometry

(defun rfx-geom (sr)
  (let* ((w (max 4 (rfx-round (* sr 0.01))))
         (stride (max 1 (truncate (/ w 40))))
         (corr (* 2 w))
         (terms (truncate (/ (+ corr stride -1) stride))))
    (setf *rfx-w* w)
    (setf *rfx-hop* (truncate (/ w 2)))
    (setf *rfx-corr* corr)
    (setf *rfx-stride* stride)
    (setf *rfx-nterms* terms)
    (setf *rfx-kmax* (truncate (/ w stride)))
    ;; _DAT_08ee92c8 = 250.0f on int16 samples over 80 decimated terms
    (setf *rfx-efloor* (* (/ 250.0 (* 32768.0 32768.0)) (/ terms 80.0)))))

;; ------------------------------------------------------- analysis signal
;; Lag search and detector run on the mono mix. A source with less bass than
;; Speechify Tom has its deficit, modelled as a Butterworth highpass at FC,
;; undone here: H_20/H_fc. Both RBJ highpasses share the (1 - z^-1)^2
;; numerator, so the ratio is g * A_fc(z) / A_20(z), phase-exact above ~40 Hz,
;; which is what the NCC needs to pick the lags it would on full-band Tom.

(defun rfx-hp-den (fc sr)
  (let* ((w (/ (* 2.0 pi fc) sr)) (cw (cos w)) (alpha (/ (sin w) (sqrt 2.0))))
    (list (+ 1.0 alpha) (* -2.0 cw) (- 1.0 alpha) cw)))

(defun rfx-unbass (x fc sr)
  (let* ((af (rfx-hp-den fc sr)) (al (rfx-hp-den 20.0 sr))
         (g (/ (+ 1.0 (nth 3 al)) (+ 1.0 (nth 3 af)))))
    (biquad-m x (* g (nth 0 af)) (* g (nth 1 af)) (* g (nth 2 af))
              (nth 0 al) (nth 1 al) (nth 2 al))))

(defun rfx-analysis (snds nch sr fc)
  (let ((x (snd-copy (aref snds 0))))
    (if (> nch 1)
        (progn
          (dotimes (c (1- nch)) (setf x (sum x (snd-copy (aref snds (1+ c))))))
          (setf x (mult (/ 1.0 nch) x))))
    (if fc (rfx-unbass x fc sr) x)))

;; ------------------------------------------------------------ input window

(defun rfx-in-init (snds nch n asrc)
  (setf *rfx-nch* nch)
  (setf *rfx-n* n)
  (setf *rfx-asrc* asrc)
  (setf *rfx-src* (make-array nch))
  (setf *rfx-buf* (make-array nch))
  (setf *rfx-bufn* (+ (* 4 *rfx-blk*) (* 8 *rfx-w*) (* 2 *rfx-corr*)))
  (setf *rfx-mix* (make-array *rfx-bufn*))
  (setf *rfx-b0* 0)
  (setf *rfx-fill* 0)
  (setf *rfx-low* 0)
  (setf *rfx-src-done* nil)
  (dotimes (c nch)
    (setf (aref *rfx-src* c) (snd-copy (aref snds c)))
    (setf (aref *rfx-buf* c) (make-array *rfx-bufn*))))

(defun rfx-grow ()
  (let* ((nb (* 2 *rfx-bufn*)) (m (make-array nb)))
    (dotimes (i *rfx-fill*) (setf (aref m i) (aref *rfx-mix* i)))
    (setf *rfx-mix* m)
    (dotimes (c *rfx-nch*)
      (let ((a (make-array nb)) (old (aref *rfx-buf* c)))
        (dotimes (i *rfx-fill*) (setf (aref a i) (aref old i)))
        (setf (aref *rfx-buf* c) a)))
    (setf *rfx-bufn* nb)))

(defun rfx-make-room ()
  (let ((shift (- *rfx-low* *rfx-b0*)))
    (if (<= shift 0)
        (rfx-grow)
        (let ((keep (- *rfx-fill* shift)))
          (dotimes (i keep)
            (setf (aref *rfx-mix* i) (aref *rfx-mix* (+ i shift))))
          (dotimes (c *rfx-nch*)
            (let ((a (aref *rfx-buf* c)))
              (dotimes (i keep) (setf (aref a i) (aref a (+ i shift))))))
          (setf *rfx-b0* (+ *rfx-b0* shift))
          (setf *rfx-fill* keep)
          (if (> (+ *rfx-fill* *rfx-blk*) *rfx-bufn*) (rfx-grow))))))

;; Make input sample HI resident (or as far as the selection goes).
(defun rfx-load (hi)
  (if (>= hi *rfx-n*) (setf hi (1- *rfx-n*)))
  (loop
    (if (or *rfx-src-done* (< hi (+ *rfx-b0* *rfx-fill*))) (return))
    (if (> (+ *rfx-fill* *rfx-blk*) *rfx-bufn*) (rfx-make-room))
    (let ((arrs (make-array *rfx-nch*)) (m (- *rfx-n* (+ *rfx-b0* *rfx-fill*)))
          (an nil))
      (dotimes (c *rfx-nch*)
        (let ((a (snd-fetch-array (aref *rfx-src* c) *rfx-blk* *rfx-blk*)))
          (setf (aref arrs c) a)
          (if (null a) (setf m 0) (setf m (min m (length a))))))
      (if *rfx-asrc*
          (progn
            (setf an (snd-fetch-array *rfx-asrc* *rfx-blk* *rfx-blk*))
            (if (null an) (setf m 0) (setf m (min m (length an))))))
      (if (<= m 0)
          (setf *rfx-src-done* t)
          (let ((base *rfx-fill*) (inv (/ 1.0 *rfx-nch*)))
            (dotimes (j m)
              (let ((s 0.0))
                (dotimes (c *rfx-nch*)
                  (let ((v (aref (aref arrs c) j)))
                    (setf (aref (aref *rfx-buf* c) (+ base j)) v)
                    (setf s (+ s v))))
                (setf (aref *rfx-mix* (+ base j)) (if an (aref an j) (* s inv)))))
            (setf *rfx-fill* (+ *rfx-fill* m))
            (if (>= (+ *rfx-b0* *rfx-fill*) *rfx-n*) (setf *rfx-src-done* t)))))))

(defun rfx-m (i)
  (if (or (< i *rfx-b0*) (>= i *rfx-n*))
      0.0
      (progn
        (if (>= i (+ *rfx-b0* *rfx-fill*)) (rfx-load i))
        (if (< i (+ *rfx-b0* *rfx-fill*))
            (aref *rfx-mix* (- i *rfx-b0*))
            0.0))))

;; Channel C samples [FROM, FROM+LEN) into a fresh array, zero past the end.
(defun rfx-take (c from len)
  (rfx-load (+ from len -1))
  (let* ((arr (make-array len)) (a (aref *rfx-buf* c))
         (lo *rfx-b0*) (top (+ *rfx-b0* *rfx-fill*)))
    (dotimes (j len)
      (let ((i (+ from j)))
        (setf (aref arr j) (if (and (>= i lo) (< i top)) (aref a (- i lo)) 0.0))))
    arr))

;; ------------------------------------------------------------ output queues

;; snd-fromarraystream insists every array has the length of the first, so
;; output is re-blocked into W-sample arrays. prologue hop + k*W + flush
;; (W - hop) is always a whole number of blocks.
(defun rfx-push (c arr)
  (let ((blk (aref *rfx-ob* c)) (k (aref *rfx-obn* c)) (w *rfx-w*))
    (dotimes (j (length arr))
      (if (null blk) (progn (setf blk (make-array w)) (setf k 0)))
      (setf (aref blk k) (aref arr j))
      (setf k (1+ k))
      (if (= k w)
          (progn
            (setf (aref *rfx-oq* c) (nconc (aref *rfx-oq* c) (list blk)))
            (setf blk nil))))
    (setf (aref *rfx-ob* c) blk)
    (setf (aref *rfx-obn* c) k)))

(defun rfx-emit-copy (from len)
  (dotimes (c *rfx-nch*) (rfx-push c (rfx-take c from len))))

(defun rfx-emit-xfade (np rp)
  (let ((w *rfx-w*))
    (dotimes (c *rfx-nch*)
      (let ((h (rfx-take c np w)) (tl (rfx-take c rp w)) (out (make-array w)))
        (dotimes (j w)
          (setf (aref out j) (+ (* (aref h j) (aref *rfx-win-in* j))
                                (* (aref tl j) (aref *rfx-win-out* j)))))
        (rfx-push c out)))))

;; ---------------------------------------------------------------- lag search
;; FUN_08ee1330 on the mono mix, both sums decimated by stride, energy updated
;; by one leaving and one entering sample per step as the engine does.

(defun rfx-find-lag (hist0 head0)
  (let* ((s *rfx-stride*) (nt *rfx-nterms*) (kmax *rfx-kmax*)
         (hd *rfx-hd*) (hi *rfx-hi*) (energy 0.0) (cs 0.0) (best 0.0) (best-lag 0))
    (rfx-load (+ head0 *rfx-corr* *rfx-w*))
    (rfx-load (+ hist0 *rfx-corr*))
    (dotimes (j (+ kmax nt)) (setf (aref hd j) (rfx-m (+ head0 (* j s)))))
    (dotimes (j nt) (setf (aref hi j) (rfx-m (+ hist0 (* j s)))))
    (dotimes (j nt)
      (let ((h (aref hd j)))
        (setf energy (+ energy (* h h)))
        (setf cs (+ cs (* h (aref hi j))))))
    (setf best (/ cs (sqrt (max energy *rfx-efloor*))))
    (do ((k 1 (1+ k))) ((> k kmax))
      (let ((leave (aref hd (1- k)))
            (enter (rfx-m (+ head0 (* (1- k) s) *rfx-corr*)))
            (c 0.0))
        (setf energy (+ (* enter enter) (- energy (* leave leave))))
        (dotimes (j nt) (setf c (+ c (* (aref hd (+ k j)) (aref hi j)))))
        (let ((score (/ c (sqrt (max energy *rfx-efloor*)))))
          (if (> score best)
              (progn (setf best score) (setf best-lag (* k s)))))))
    best-lag))

;; -------------------------------------------------------------------- walk

(defun rfx-walk-init (nch)
  (let ((w *rfx-w*))
    (setf *rfx-oq* (make-array nch))
    (setf *rfx-ob* (make-array nch))
    (setf *rfx-obn* (make-array nch))
    (dotimes (c nch) (setf (aref *rfx-obn* c) 0))
    (setf *rfx-win-in* (make-array w))
    (setf *rfx-win-out* (make-array w))
    (let ((step (/ 1.0 w)) (rising 0.0) (falling 1.0))
      (dotimes (i w)
        (setf (aref *rfx-win-in* i) rising)
        (setf (aref *rfx-win-out* i) falling)
        (setf rising (+ rising step))
        (setf falling (- falling step))))
    (setf *rfx-hd* (make-array (+ *rfx-kmax* *rfx-nterms* 1)))
    (setf *rfx-hi* (make-array *rfx-nterms*))
    (setf *rfx-state* 'prologue)
    (setf *rfx-rp* 0)))

;; FUN_08ee1640: stops/affricates pass through when they would be stretched.
(defun rfx-step (neff tgt plo)
  (if (and plo (>= (truncate tgt) neff))
      (progn (setf *rfx-scale* 1.0) (setf *rfx-acc* (+ *rfx-acc* neff)))
      (progn (setf *rfx-scale* (if (> tgt 0.0) (/ (float neff) tgt) 1.0))
             (setf *rfx-acc* (+ *rfx-acc* tgt))))
  (setf *rfx-out-end* (truncate *rfx-acc*)))

(defun rfx-first-unit ()
  (let ((u (rfx-next-unit)))
    (if (null u)
        nil
        (progn
          (setf *rfx-in-base* 0)
          (setf *rfx-next-base* (car u))
          (setf *rfx-out-pos* *rfx-hop*)
          (setf *rfx-out-base* 0)
          (setf *rfx-acc* 0.0)
          (rfx-step (max 1 (car u)) (* (car u) *rfx-factor*) (cdr u))
          t))))

;; FUN_08ee33f0's unit advance: true while a frame is owed.
(defun rfx-advance ()
  (loop
    (if (> *rfx-out-end* (+ *rfx-out-pos* *rfx-w*)) (return t))
    (let ((u (rfx-next-unit)))
      (if (null u) (return nil))
      (setf *rfx-out-base* *rfx-out-end*)
      (setf *rfx-in-base* *rfx-next-base*)
      (setf *rfx-next-base* (+ *rfx-next-base* (car u)))
      (rfx-step (max 1 (car u)) (* (car u) *rfx-factor*) (cdr u)))))

(defun rfx-frame ()
  (let* ((w *rfx-w*) (hop *rfx-hop*) (rp *rfx-rp*)
         (ideal (+ *rfx-in-base*
                   (truncate (* (- (+ *rfx-out-pos* w) *rfx-out-base*) *rfx-scale*))))
         (delta 0))
    (if (< ideal 0) (setf ideal 0))
    (setf delta (- ideal (+ rp w)))
    (if (or (and (< delta hop) (>= delta (- hop)))
            (< *rfx-n* (+ ideal w hop)))
        (progn (setf *rfx-low* rp) (rfx-emit-copy rp w))
        (let ((base (max 0 (- ideal w hop))))
          (setf *rfx-low* (min rp base))
          (let ((np (+ base (rfx-find-lag rp base))))
            (rfx-emit-xfade np rp)
            (setf rp np))))
    (setf *rfx-rp* (+ rp w))
    (setf *rfx-out-pos* (+ *rfx-out-pos* w))))

;; One step of the span: returns nil once everything has been emitted.
(defun rfx-produce ()
  (case *rfx-state*
    (prologue
     (rfx-emit-copy 0 *rfx-hop*)
     (setf *rfx-rp* *rfx-hop*)
     (setf *rfx-state*
           (if (and (> (- *rfx-n* *rfx-hop*) *rfx-rp*) (rfx-first-unit)) 'walk 'flush))
     t)
    (walk
     (if (rfx-advance)
         (progn (rfx-frame) t)
         (progn (setf *rfx-state* 'flush) (rfx-produce))))
    (flush
     (setf *rfx-low* *rfx-rp*)
     (rfx-emit-copy *rfx-rp* (- *rfx-w* *rfx-hop*))
     (setf *rfx-state* 'done)
     (rfx-plan-close)
     t)
    (t nil)))

(defun rfx-pull (c)
  (loop
    (let ((q (aref *rfx-oq* c)))
      (if q
          (progn (setf (aref *rfx-oq* c) (cdr q)) (return (car q)))
          (if (not (rfx-produce)) (return nil))))))

;; *rfx-debug-fp* (tests only, opened by the caller with *error-output* bound
;; to it): XLISP's error text never crosses Audacity's scripting pipe, so it
;; goes to a file, closed on the first error so the message reaches disk.
(defun rfx-debug-close ()
  (if *rfx-debug-fp* (progn (close *rfx-debug-fp*) (setf *rfx-debug-fp* nil))))

(defun rfx-pull-guarded (c)
  (if *rfx-debug-fp*
      (let ((r (errset (rfx-pull c) t)))
        (if r
            (progn (if (null (car r)) (rfx-debug-close)) (car r))
            (progn (rfx-debug-close) nil)))
      (rfx-pull c)))

(setf rfx-out-class (send class :new '(ch)))
(send rfx-out-class :answer :isnew '(c) '((setf ch c)))
(send rfx-out-class :answer :next '() '((rfx-pull-guarded ch)))

;; ------------------------------------------------------------- unit source

(defun rfx-plan-open ()
  (setf *rfx-plan-fp* nil)
  (setf *rfx-plan-pos* 0)
  (if (and (boundp '*rfx-plan-path*) *rfx-plan-path*)
      (setf *rfx-plan-fp* (open *rfx-plan-path* :direction :output))))

(defun rfx-plan-close ()
  (if *rfx-plan-fp* (progn (close *rfx-plan-fp*) (setf *rfx-plan-fp* nil))))

(defun rfx-next-unit ()
  (let ((u (if *rfx-detect* (rfx-det-next-unit) (rfx-uniform-next-unit))))
    (if (and u *rfx-plan-fp*)
        (progn
          (format *rfx-plan-fp* "~A ~A ~A~%" *rfx-plan-pos* (+ *rfx-plan-pos* (car u))
                  (if (cdr u) 1 0))
          (setf *rfx-plan-pos* (+ *rfx-plan-pos* (car u)))))
    u))

(defun rfx-uniform-next-unit ()
  (if *rfx-uni-done*
      nil
      (progn (setf *rfx-uni-done* t) (cons *rfx-n* nil))))

;; ---------------------------------------------------------------- detector

(defun rfx-env (y win hop) (snd-avg (mult y y) win hop OP-AVERAGE))

(defun rfx-det-init (x sr n)
  (let* ((hop (max 1 (rfx-round (/ sr 1000.0))))
         (win (max 1 (rfx-round (/ (* 5.0 sr) 1000.0))))
         (top (min 3800.0 (* 0.45 sr)))
         (r *rfx-ring*))
    (setf *rfx-det-hop* hop)
    (setf *rfx-det-win* win)
    (setf *rfx-det-half* (truncate (/ win 2)))
    (setf *rfx-det-nfr* (if (>= n win) (1+ (truncate (/ (- n win) hop))) 0))
    (setf *rfx-env* (vector (rfx-env (lowpass2 x top) win hop)
                            (rfx-env (lowpass2 x 400.0) win hop)
                            (rfx-env (lowpass2 (highpass2 x 400.0) 2500.0) win hop)
                            (rfx-env (lowpass2 (highpass2 x 2500.0) top) win hop)))
    (setf *rfx-env-arr* (make-array *rfx-bands*))
    (setf *rfx-env-i* (make-array *rfx-bands*))
    (setf *rfx-det-e* (make-array *rfx-bands*))
    (setf *rfx-det-rel* (make-array *rfx-bands*))
    (dotimes (b *rfx-bands*)
      (setf (aref *rfx-env-i* b) 0)
      (setf (aref *rfx-det-e* b) (make-array r))
      (setf (aref *rfx-det-rel* b) (make-array r)))
    (setf *rfx-dq* (make-array r))
    (setf *rfx-dqh* 0)
    (setf *rfx-dqt* 0)
    (setf *rfx-det-j* 0)
    (setf *rfx-det-k1* 0)
    (setf *rfx-det-k2* 0)
    (setf *rfx-det-finished* nil)
    (setf *rfx-det-pos* 0)
    (setf *rfx-det-chunk* (max 1 (rfx-round (* 0.05 sr))))
    (setf *rfx-uq* nil)
    (setf *rfx-pp-in* nil)
    (setf *rfx-pp-s* 0)
    (setf *rfx-pp-hashi* nil)
    (setf *rfx-pp-pend* nil)))

(defun rfx-env-next (b)
  (let ((a (aref *rfx-env-arr* b)) (i (aref *rfx-env-i* b)))
    (if (or (null a) (>= i (length a)))
        (progn
          (setf a (snd-fetch-array (aref *rfx-env* b) *rfx-env-blk* *rfx-env-blk*))
          (setf (aref *rfx-env-arr* b) a)
          (setf i 0)))
    (if (null a)
        nil
        (progn (setf (aref *rfx-env-i* b) (1+ i)) (aref a i)))))

;; Read envelope frame J into the dB ring and the sliding-max deque.
(defun rfx-det-read ()
  (if (>= *rfx-det-j* *rfx-det-nfr*)
      nil
      (let ((j *rfx-det-j*) (r *rfx-ring*) (ok t))
        (dotimes (b *rfx-bands*)
          (let ((v (rfx-env-next b)))
            (if (null v)
                (setf ok nil)
                (setf (aref (aref *rfx-det-e* b) (rem j r))
                      (* 4.342944819032518 (log (max v 1.0e-10)))))))
        (if (not ok)
            (progn (setf *rfx-det-nfr* j) nil)
            (let ((ej (aref (aref *rfx-det-e* 0) (rem j r))))
              (loop
                (if (or (= *rfx-dqt* *rfx-dqh*)
                        (> (aref (aref *rfx-det-e* 0)
                                 (rem (aref *rfx-dq* (rem (1- *rfx-dqt*) r)) r))
                           ej))
                    (return))
                (setf *rfx-dqt* (1- *rfx-dqt*)))
              (setf (aref *rfx-dq* (rem *rfx-dqt* r)) j)
              (setf *rfx-dqt* (1+ *rfx-dqt*))
              (setf *rfx-det-j* (1+ j))
              t)))))

(defun rfx-det-rel (k)
  (let ((r *rfx-ring*) (lo (- k *rfx-local-ms*)))
    (loop
      (if (>= (aref *rfx-dq* (rem *rfx-dqh* r)) lo) (return))
      (setf *rfx-dqh* (1+ *rfx-dqh*)))
    (let ((ref (aref (aref *rfx-det-e* 0) (rem (aref *rfx-dq* (rem *rfx-dqh* r)) r))))
      (dotimes (b *rfx-bands*)
        (setf (aref (aref *rfx-det-rel* b) (rem k r))
              (max (- (aref (aref *rfx-det-e* b) (rem k r)) ref) *rfx-floor-db*))))))

;; Band B's relative level at frame F, clipped to the frames computed so far
;; (which is the whole file by the time clipping at the top can matter).
(defun rfx-r (b f)
  (let ((top (1- *rfx-det-k1*)))
    (aref (aref *rfx-det-rel* b)
          (rem (if (< f 0) 0 (if (> f top) top f)) *rfx-ring*))))

(defun rfx-frame-sample (k) (+ (* k *rfx-det-hop*) *rfx-det-half*))

(defun rfx-uq-add (nat plo)
  (if (> nat 0) (setf *rfx-uq* (nconc *rfx-uq* (list (cons nat plo))))))

(defun rfx-pp-final ()
  (let ((s (car *rfx-pp-pend*)) (e (cdr *rfx-pp-pend*)))
    (setf *rfx-pp-pend* nil)
    (if (>= (- e s) (nth 2 *rfx-pp*))
        (let ((a (max *rfx-det-pos* (min *rfx-n* (rfx-frame-sample s))))
              (b (min *rfx-n* (rfx-frame-sample e))))
          (if (> b a)
              (progn
                (rfx-uq-add (- a *rfx-det-pos*) nil)
                (rfx-uq-add (- b a) t)
                (setf *rfx-det-pos* b)))))))

(defun rfx-pp-run-end (s e)
  (if *rfx-pp-hashi*
      (if (and *rfx-pp-pend* (<= (- s (cdr *rfx-pp-pend*)) (nth 3 *rfx-pp*)))
          (setf *rfx-pp-pend* (cons (car *rfx-pp-pend*) e))
          (progn
            (if *rfx-pp-pend* (rfx-pp-final))
            (setf *rfx-pp-pend* (cons s e))))))

(defun rfx-pp-feed (k p)
  (if (>= p (nth 1 *rfx-pp*))
      (progn
        (if (not *rfx-pp-in*)
            (progn (setf *rfx-pp-in* t) (setf *rfx-pp-s* k) (setf *rfx-pp-hashi* nil)))
        (if (>= p (nth 0 *rfx-pp*)) (setf *rfx-pp-hashi* t)))
      (progn
        (if *rfx-pp-in* (rfx-pp-run-end *rfx-pp-s* k))
        (setf *rfx-pp-in* nil)
        (if (and *rfx-pp-pend* (>= (- k (cdr *rfx-pp-pend*)) (nth 3 *rfx-pp*)))
            (rfx-pp-final))))
  ;; Frames before the earliest open segment can no longer become plosive.
  (let* ((fs (cond (*rfx-pp-pend* (car *rfx-pp-pend*))
                   (*rfx-pp-in* *rfx-pp-s*)
                   (t (1+ k))))
         (smp (min *rfx-n* (rfx-frame-sample fs))))
    (if (>= (- smp *rfx-det-pos*) *rfx-det-chunk*)
        (progn (rfx-uq-add (- smp *rfx-det-pos*) nil) (setf *rfx-det-pos* smp)))))

(defun rfx-det-pump (last)
  (loop
    (if (> *rfx-det-k1* (- last *rfx-local-ms*)) (return))
    (rfx-det-rel *rfx-det-k1*)
    (setf *rfx-det-k1* (1+ *rfx-det-k1*)))
  (loop
    (if (> *rfx-det-k2* (- *rfx-det-k1* 1 *rfx-max-offset*)) (return))
    (rfx-pp-feed *rfx-det-k2* (rfx-prob *rfx-det-k2*))
    (setf *rfx-det-k2* (1+ *rfx-det-k2*))))

(defun rfx-det-finish ()
  (let ((nfr *rfx-det-nfr*))
    (loop
      (if (>= *rfx-det-k1* nfr) (return))
      (rfx-det-rel *rfx-det-k1*)
      (setf *rfx-det-k1* (1+ *rfx-det-k1*)))
    (loop
      (if (>= *rfx-det-k2* nfr) (return))
      (rfx-pp-feed *rfx-det-k2* (rfx-prob *rfx-det-k2*))
      (setf *rfx-det-k2* (1+ *rfx-det-k2*)))
    (if *rfx-pp-in* (rfx-pp-run-end *rfx-pp-s* nfr))
    (setf *rfx-pp-in* nil)
    (if *rfx-pp-pend* (rfx-pp-final))
    (setf *rfx-det-finished* t)))

(defun rfx-det-next-unit ()
  (loop
    (if *rfx-uq*
        (let ((u (car *rfx-uq*))) (setf *rfx-uq* (cdr *rfx-uq*)) (return u)))
    (if *rfx-det-finished*
        (if (< *rfx-det-pos* *rfx-n*)
            (let ((u (cons (- *rfx-n* *rfx-det-pos*) nil)))
              (setf *rfx-det-pos* *rfx-n*)
              (return u))
            (return nil)))
    (if (rfx-det-read)
        (rfx-det-pump (1- *rfx-det-j*))
        (rfx-det-finish))))

;; -------------------------------------------------------------------- main

;; Source-voice presets: Speechify Tom as recorded, then the order-2 highpass
;; that best fits each voice's bass deficit against it (pooled LTAS, 45-1000
;; Hz, fit residual < 0.9 dB).
(defun rfx-source-fc (source cutoff)
  (case source
    (1 130.0)
    (2 70.0)
    (3 (if (> cutoff 0) (float cutoff) nil))
    (t nil)))

(defun rfx-main (snd rate guard source cutoff)
  (let* ((stereo (arrayp snd))
         (nch (if stereo (length snd) 1))
         (snds (if stereo snd (vector snd)))
         (sr (snd-srate (aref snds 0)))
         (t0 (snd-t0 (aref snds 0)))
         (n (truncate len))
         (fc (rfx-source-fc source cutoff)))
    (rfx-geom sr)
    (if (not (boundp '*rfx-debug-fp*)) (setf *rfx-debug-fp* nil))
    (if (and fc (>= fc (* 0.45 sr))) (setf fc nil))
    (if (or (= rate 100) (< n (* 6 *rfx-w*)))
        snd
        (let ((outs (make-array nch)))
          (setf *rfx-factor* (/ 100.0 rate))
          (setf *rfx-detect* (= guard 0))
          (setf *rfx-uni-done* nil)
          (rfx-in-init snds nch n (if fc (rfx-analysis snds nch sr fc) nil))
          (rfx-walk-init nch)
          (if *rfx-detect* (rfx-det-init (rfx-analysis snds nch sr fc) sr n))
          (rfx-plan-open)
          (dotimes (c nch)
            (setf (aref outs c)
                  (snd-fromarraystream t0 sr (send rfx-out-class :new c))))
          (if stereo outs (aref outs 0))))))
