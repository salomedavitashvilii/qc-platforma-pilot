# -*- coding: utf-8 -*-
"""T-045 — სინთეტიკური (ტესტის) გასაღებები. რეალური გასაღები ტესტში არასოდეს."""
import base64
import os

from app import config


def b64(n=32) -> str:
    return base64.b64encode(os.urandom(n)).decode("ascii")


def use_test_keys(monkeypatch, idx=None, enc=None, idx_id="t-idx-1", enc_id="t-enc-1", idx_prev="", enc_prev=""):
    """config-ში ტესტის გასაღებები (monkeypatch-ით — ტესტის შემდეგ ბრუნდება)."""
    idx, enc = idx or b64(32), enc or b64(32)
    for k, v in (("PID_IDX_KEY", idx), ("PID_IDX_KEY_ID", idx_id), ("PID_IDX_KEYS_PREVIOUS", idx_prev),
                 ("PID_ENC_KEY", enc), ("PID_ENC_KEY_ID", enc_id), ("PID_ENC_KEYS_PREVIOUS", enc_prev)):
        monkeypatch.setattr(config, k, v)
    return {"idx": idx, "enc": enc, "idx_id": idx_id, "enc_id": enc_id}
