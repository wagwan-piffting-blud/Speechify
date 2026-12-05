"""AP-BWE 8 -> 16 kHz training on the Tom channel (AP-BWE train/train_16k.py with TomDataset, a step budget, and the
unbound-checkpoint fix).
  python train_tom.py --checkpoint_path CKPT_DIR [--max_steps 120000]"""
import argparse
import itertools
import json
import os
import sys
import time
import warnings
from pathlib import Path

warnings.simplefilter(action="ignore", category=FutureWarning)
HERE = Path(__file__).resolve().parent
from tb_paths import VOICE, WORK  # noqa: E402
sys.path.insert(0, str(HERE / "AP-BWE"))
import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from torch.utils.data import DataLoader  # noqa: E402
from torch.utils.tensorboard import SummaryWriter  # noqa: E402

from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict, build_env  # noqa: E402
from models.model import (APNet_BWE_Model, MultiPeriodDiscriminator, MultiResolutionAmplitudeDiscriminator,  # noqa: E402
                          MultiResolutionPhaseDiscriminator, cal_lsd, cal_snr, discriminator_loss, feature_loss,
                          generator_loss, phase_losses)
from utils import load_checkpoint, save_checkpoint, scan_checkpoint  # noqa: E402

from tom_dataset import TomDataset  # noqa: E402

torch.backends.cudnn.benchmark = True


def train(a, h):
    torch.cuda.manual_seed(h.seed)
    device = torch.device("cuda:0")
    generator = APNet_BWE_Model(h).to(device)
    mpd = MultiPeriodDiscriminator().to(device)
    mrad = MultiResolutionAmplitudeDiscriminator().to(device)
    mrpd = MultiResolutionPhaseDiscriminator().to(device)
    print("generator params", sum(p.numel() for p in generator.parameters()))
    os.makedirs(os.path.join(a.checkpoint_path, "logs"), exist_ok=True)

    cp_g = scan_checkpoint(a.checkpoint_path, "g_")
    cp_do = scan_checkpoint(a.checkpoint_path, "do_")
    steps, last_epoch, state_dict_do = 0, -1, None
    if cp_g and cp_do:
        state_dict_g = load_checkpoint(cp_g, device)
        state_dict_do = load_checkpoint(cp_do, device)
        generator.load_state_dict(state_dict_g["generator"])
        mpd.load_state_dict(state_dict_do["mpd"])
        mrad.load_state_dict(state_dict_do["mrad"])
        mrpd.load_state_dict(state_dict_do["mrpd"])
        steps = state_dict_do["steps"] + 1
        last_epoch = state_dict_do["epoch"]

    optim_g = torch.optim.AdamW(generator.parameters(), h.learning_rate, betas=[h.adam_b1, h.adam_b2])
    optim_d = torch.optim.AdamW(itertools.chain(mrad.parameters(), mrpd.parameters(), mpd.parameters()),
                                h.learning_rate, betas=[h.adam_b1, h.adam_b2])
    if state_dict_do is not None:
        optim_g.load_state_dict(state_dict_do["optim_g"])
        optim_d.load_state_dict(state_dict_do["optim_d"])
    scheduler_g = torch.optim.lr_scheduler.ExponentialLR(optim_g, gamma=h.lr_decay, last_epoch=last_epoch)
    scheduler_d = torch.optim.lr_scheduler.ExponentialLR(optim_d, gamma=h.lr_decay, last_epoch=last_epoch)

    trainset = TomDataset(a.data_dir, "train", h.segment_size, a.epoch_steps * h.batch_size)
    train_loader = DataLoader(trainset, num_workers=h.num_workers, shuffle=False, batch_size=h.batch_size,
                              pin_memory=True, drop_last=True, persistent_workers=True)
    validset = TomDataset(a.data_dir, "val", 32000, 60, seed=7)
    validation_loader = DataLoader(validset, num_workers=1, shuffle=False, batch_size=1, pin_memory=True)
    sw = SummaryWriter(os.path.join(a.checkpoint_path, "logs"))

    generator.train()
    mpd.train()
    mrad.train()
    mrpd.train()
    epoch = max(0, last_epoch)
    while steps <= a.max_steps:
        start = time.time()
        for batch in train_loader:
            start_b = time.time()
            audio_wb, audio_nb = (t.to(device, non_blocking=True) for t in batch)
            mag_wb, pha_wb, com_wb = amp_pha_stft(audio_wb, h.n_fft, h.hop_size, h.win_size)
            mag_nb, pha_nb, com_nb = amp_pha_stft(audio_nb, h.n_fft, h.hop_size, h.win_size)
            mag_wb_g, pha_wb_g, com_wb_g = generator(mag_nb, pha_nb)
            audio_wb_g = amp_pha_istft(mag_wb_g, pha_wb_g, h.n_fft, h.hop_size, h.win_size)
            mag_wb_g_hat, pha_wb_g_hat, com_wb_g_hat = amp_pha_stft(audio_wb_g, h.n_fft, h.hop_size, h.win_size)
            audio_wb, audio_wb_g = audio_wb.unsqueeze(1), audio_wb_g.unsqueeze(1)

            optim_d.zero_grad()
            audio_df_r, audio_df_g, _, _ = mpd(audio_wb, audio_wb_g.detach())
            loss_disc_f, _, _ = discriminator_loss(audio_df_r, audio_df_g)
            spec_da_r, spec_da_g, _, _ = mrad(audio_wb, audio_wb_g.detach())
            loss_disc_a, _, _ = discriminator_loss(spec_da_r, spec_da_g)
            spec_dp_r, spec_dp_g, _, _ = mrpd(audio_wb, audio_wb_g.detach())
            loss_disc_p, _, _ = discriminator_loss(spec_dp_r, spec_dp_g)
            loss_disc_all = (loss_disc_a + loss_disc_p) * 0.1 + loss_disc_f
            loss_disc_all.backward()
            torch.nn.utils.clip_grad_norm_(parameters=mpd.parameters(), max_norm=10, norm_type=2)
            torch.nn.utils.clip_grad_norm_(parameters=mrad.parameters(), max_norm=10, norm_type=2)
            torch.nn.utils.clip_grad_norm_(parameters=mrpd.parameters(), max_norm=10, norm_type=2)
            optim_d.step()

            optim_g.zero_grad()
            loss_mag = F.mse_loss(mag_wb, mag_wb_g) * 45
            loss_ip, loss_gd, loss_iaf = phase_losses(pha_wb, pha_wb_g)
            loss_pha = (loss_ip + loss_gd + loss_iaf) * 100
            loss_com = F.mse_loss(com_wb, com_wb_g) * 90
            loss_stft = F.mse_loss(com_wb_g, com_wb_g_hat) * 90
            audio_df_r, audio_df_g, fmap_f_r, fmap_f_g = mpd(audio_wb, audio_wb_g)
            spec_da_r, spec_da_g, fmap_a_r, fmap_a_g = mrad(audio_wb, audio_wb_g)
            spec_dp_r, spec_dp_g, fmap_p_r, fmap_p_g = mrpd(audio_wb, audio_wb_g)
            loss_fm = (feature_loss(fmap_a_r, fmap_a_g) + feature_loss(fmap_p_r, fmap_p_g)) * 0.1 \
                + feature_loss(fmap_f_r, fmap_f_g)
            loss_gen = (generator_loss(spec_da_g)[0] + generator_loss(spec_dp_g)[0]) * 0.1 \
                + generator_loss(audio_df_g)[0]
            loss_gen_all = loss_mag + loss_pha + loss_com + loss_stft + loss_gen + loss_fm
            loss_gen_all.backward()
            torch.nn.utils.clip_grad_norm_(parameters=generator.parameters(), max_norm=10, norm_type=2)
            optim_g.step()

            if steps % a.stdout_interval == 0:
                print(f"Steps : {steps:d}, Gen Loss: {loss_gen_all:4.3f}, Magnitude Loss : "
                      f"{F.mse_loss(mag_wb, mag_wb_g).item():4.3f}, s/b : {time.time() - start_b:4.3f}", flush=True)
            if steps % a.checkpoint_interval == 0 and steps != 0:
                save_checkpoint(f"{a.checkpoint_path}/g_{steps:08d}", {"generator": generator.state_dict()})
                save_checkpoint(f"{a.checkpoint_path}/do_{steps:08d}",
                                {"mpd": mpd.state_dict(), "mrad": mrad.state_dict(), "mrpd": mrpd.state_dict(),
                                 "optim_g": optim_g.state_dict(), "optim_d": optim_d.state_dict(), "steps": steps,
                                 "epoch": epoch})
            if steps % a.summary_interval == 0:
                sw.add_scalar("Training/Generator Loss", loss_gen_all, steps)
                sw.add_scalar("Training/Magnitude Loss", loss_mag / 45, steps)
            if steps % a.validation_interval == 0:
                generator.eval()
                snr_t, lsd_t, lsd_hb_t = 0.0, 0.0, 0.0
                with torch.no_grad():
                    for j, (vw, vn) in enumerate(validation_loader):
                        vw, vn = vw.to(device), vn.to(device)
                        m_nb, p_nb, _ = amp_pha_stft(vn, h.n_fft, h.hop_size, h.win_size)
                        m_g, p_g, _ = generator(m_nb, p_nb)
                        vg = amp_pha_istft(m_g, p_g, h.n_fft, h.hop_size, h.win_size)
                        n = min(vg.shape[-1], vw.shape[-1])
                        snr_t += cal_snr(vg[..., :n], vw[..., :n]).item()
                        lsd_t += cal_lsd(vg[..., :n], vw[..., :n]).item()
                        sg_ = torch.stft(vg[..., :n], 1024, 256, window=torch.hann_window(1024, device=device),
                                         return_complex=True).abs() ** 2
                        sr_ = torch.stft(vw[..., :n], 1024, 256, window=torch.hann_window(1024, device=device),
                                         return_complex=True).abs() ** 2
                        hb = slice(256, 513)
                        lsd_hb_t += torch.sqrt(((torch.log10(sg_[:, hb] + 1e-8) - torch.log10(sr_[:, hb] + 1e-8))
                                                ** 2).mean(1)).mean().item()
                        if j < 3:
                            sw.add_audio(f"generated/audio_g_{j}", vg[0], steps, h.hr_sampling_rate)
                            if steps == 0:
                                sw.add_audio(f"gt/audio_wb_{j}", vw[0], steps, h.hr_sampling_rate)
                                sw.add_audio(f"gt/audio_nb_{j}", vn[0], steps, h.hr_sampling_rate)
                k = j + 1
                print(f"Steps : {steps:d}, VAL SNR {snr_t / k:5.2f} dB  LSD {lsd_t / k:5.3f}  LSD 4-8k "
                      f"{lsd_hb_t / k:5.3f}", flush=True)
                sw.add_scalar("Validation/SNR", snr_t / k, steps)
                sw.add_scalar("Validation/LSD", lsd_t / k, steps)
                sw.add_scalar("Validation/LSD_4-8k", lsd_hb_t / k, steps)
                generator.train()
            steps += 1
            if steps > a.max_steps:
                break
        scheduler_g.step()
        scheduler_d.step()
        epoch += 1
        print(f"epoch {epoch} took {int(time.time() - start)} s", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data_dir", default=str(WORK / "tombwe" / "data"))
    p.add_argument("--checkpoint_path", default=str(WORK / "tombwe" / f"cp_{VOICE}"))
    p.add_argument("--config", default=str(HERE / "config_tom.json"))
    p.add_argument("--max_steps", default=120000, type=int)
    p.add_argument("--epoch_steps", default=2500, type=int)
    p.add_argument("--stdout_interval", default=50, type=int)
    p.add_argument("--checkpoint_interval", default=5000, type=int)
    p.add_argument("--summary_interval", default=100, type=int)
    p.add_argument("--validation_interval", default=2500, type=int)
    a = p.parse_args()
    h = AttrDict(json.loads(open(a.config).read()))
    build_env(a.config, "config.json", a.checkpoint_path)
    torch.manual_seed(h.seed)
    train(a, h)


if __name__ == "__main__":
    main()
