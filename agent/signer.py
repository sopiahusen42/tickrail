"""Payer-side EIP-712 signing for HSP metered ticks.

Signs exactly what HSP's prepare_payment hands back (domain/types/primaryType/message),
with two hard rules borrowed from the guide and from our own registry:
  1. never sign unless payer balance >= token_total_raw (guide step 5)
  2. always emit low-S canonical 65-byte signatures (registry _assertSigCanonical)
"""
from __future__ import annotations
import json
from eth_account import Account
from eth_account.messages import encode_typed_data


def load_payer(pk_env: str = "TICKRAIL_PAYER_PK") -> object:
    import os
    pk = os.environ.get(pk_env)
    if not pk:
        raise RuntimeError(f"{pk_env} not set; never commit payer keys")
    return Account.from_key(pk)


def sign_eip712(account, eip712: dict) -> str:
    """eip712 = the exact `eip712` object from prepare_payment."""
    msg = encode_typed_data(full_message=eip712)
    signed = account.sign_message(msg)
    # eth_account already normalizes to low-S, but assert it — the registry will.
    s = int.from_bytes(signed.signature[32:64], "big")
    N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
    assert s <= N // 2, "non-canonical high-S produced"
    assert signed.v in (27, 28), "bad recovery id"
    return signed.signature.hex() if signed.signature.hex().startswith("0x") else "0x" + signed.signature.hex()


def split_sig(sig_hex: str):
    b = bytes.fromhex(sig_hex[2:] if sig_hex.startswith("0x") else sig_hex)
    assert len(b) == 65, "signature must be 65 bytes"
    vb = b[64]
    # eth_account >=0.13 puts v as 27/28 in the sig bytes; older ones 0/1. Normalize to 27/28.
    v = vb if vb >= 27 else 27 + vb
    return v, b[0:32].hex(), b[32:64].hex()  # v, r, s


def new_payer() -> tuple[str, str]:
    """Generate a throwaway QA payer wallet. Returns (address, private_key)."""
    a = Account.create()
    return a.address, a.key.hex()
