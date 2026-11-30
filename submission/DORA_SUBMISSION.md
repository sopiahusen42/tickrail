# DoraHacks submission — Tickrail

**Event:** HSK Chain Horizon Hackathon · Seoul (`https://dorahacks.io/hackathon/hskchainseoul`)
**Track:** Track 2 — Agent Payments & A2A Settlement (uses the official HSP Agentic Payment MCP)
**Deadline:** 2026-12-03 13:00 KST

---

## Project name

**Tickrail**

## Tagline (≤ 1 line)

Metered, cryptographically-verifiable agent-to-agent settlement on HSK Chain: HSP broadcasts, the chain guarantees.

## Description (paste into DoraHacks)

Agents don't consume invoices — they consume streams: price ticks, API lookups, rented GPU
minutes, feed updates. Existing payment rails (including x402-style one-shot flows) settle
per request and make the payee depend on the gateway's self-report. For reusable mandates —
one cart mandate authorizing many payments — "was this specific micro-payment really
authorized by the payer, and was it already spent?" is answered by trusting the gateway.

**Tickrail keeps HSP as the official execution gateway and adds a trust-but-verify
settlement layer on HSK Chain.** Every tick follows the prescribed HSP sequence
(`prepare_payment` → wallet EIP-712 signature → `finalize_payment` → `submit_payment` →
poll `query_payment` to `payment-finalized`), and then a registry contract
independently re-derives the Circle-canonical `TransferWithAuthorization` EIP-712 digest,
recovers the payer's signature with `ecrecover`, and enforces the payer's economic
intent as chain-level invariants:

- **Signer authenticity** — the recovered signer must equal the meter's registered payer
  (a forged or spoofed tick reverts).
- **Cumulative cap** — `spent + value ≤ cap` across the whole reusable mandate
  (overspend reverts, no matter who submits).
- **Replay protection** — each authorization hash (`authHash`) is consumable once.
- **Signature canonicality** — low-S, v ∈ {27,28}; malleated copies of a valid
  signature are rejected, so receipts are unique.
- **Validity window** — `fromTimestamp ≤ now < toTimestamp`, plus meter expiry.
- **Cross-chain exactness** — the EIP-712 domain pins the *token* chain and token
  contract, so one registry can audit USDC on Sepolia today and on HSK Chain / Base /
  Arbitrum / BSC after migration, without changing the contract.

The seller agent serves a resource **only after reading the settled tick from the chain**
(never from the buyer's message), consumes each `authHash` once on its side, and can
reconcile delivered-resources against on-chain ticks and token balances at any time.
`recordSettlement` anchors the HSP evidence — `flow_id`, `payment_request_id`, and the
gateway transaction hash (`payment.tx_signature`) — to the verified tick, giving both
agents and the platform a tamper-evident audit trail per engagement.

**Demo (recorded, reproducible — and running on a real chain):** two transcripts are in the repo.

- `agent/e2e_testnet.py` → **live HSK Chain Testnet (chainId 133)**, `docs/TESTNET_TRANSCRIPT.txt`.
  Registry `0xAD4a75ac13FD1bff4cd54aE1F168E4Dc25ae1501` and EIP-3009 stand-in
  `0xaf50eFc707E40458929D58a67F708B2bC717dD05`, **both verified with public source on the
  explorer**. Three ticks through the full HSP sequence, nine real transactions, a three-way
  audit (`token events(AuthorizationUsed)=3 == registry.ticks=3 == seller_bal=300000`) and the
  attack suite rejected **by the chain itself**, with its own error selectors:
  `0x8b74ea70` (UsedAuth / replay), `0x5cd5d233` (BadSignature / payee forgery),
  `0x342fa66d` (OverCap / 1.00 USDC against a 0.35 cap).
- `agent/e2e.py` → local anvil, `docs/DEMO_TRANSCRIPT.txt`, same flow plus the fourth attack
  (seller receipt-replay → 402) and the seller reconcile. It boots its own chain, so it needs
  no gas and no faucet.

16 Foundry unit tests cover the same invariants plus the Permit2 branch and permissions.

**HSP integration status (honest):** all 8 mandatory tools are implemented client-side and
faithfully mocked (exact wire shapes from the Agentic Payment Guide rev 2026-10-30,
including `quote_expires_at` RFC3339, the `payment-safe` vs `payment-finalized`
distinction, `30043` re-quote rule, `expected_merchant_name`/`attribution_verified`, and
the never-self-constructed JWT). Live QA calls to `mcp-qa.hashkeymerchant.com` currently
return a Cloudflare 403 because the guide requires the team's egress IP to be allowlisted
by HSP Operations first (our IPv4: 85.190.124.85). Switching from mock to live is a single
env var (`TICKRAIL_HSP_MODE=real`); no gateway response has been fabricated anywhere.

**Deployment:** live on **HSK Chain Mainnet (chainId 177)** and **HSK Chain Testnet (chainId 133)**
— same bytecode on both; the functional proof (3 settled ticks, 3 blocked attacks) runs on testnet.

| Artifact | Address | Explorer |
|---|---|---|
| `MeteredSettlementRegistry` | `0xAD4a75ac13FD1bff4cd54aE1F168E4Dc25ae1501` | verified, source public |
| deploy tx | `0x04730962c87cfeb4fca04b365b62033e1696ab995cd5044dcb67625009944037` | status 0x1 |
| EIP-3009 stand-in token | `0xaf50eFc707E40458929D58a67F708B2bC717dD05` | verified, ctor arg `0x85` |

**MAINNET: DEPLOYED 2026-11-30 (chainId 177) — the organizer's demo-selection gate is met.**
`MeteredSettlementRegistry` lives at `0xe8731741d653c2DD340B0e330356F79a499a397e`, deploy tx
`0xc5b337bcb5cb5ebff3176d9218c5a9513d8dc0d9dedc3477ae6745760a91e0af` (status 0x1, gasUsed
1,737,643 @ 500.001 gwei = 0.8693 HSK ≈ $0.07 (execution 0.8688 + 0.0005 L1 DA fee), block 30,859,335). Its runtime bytecode is
sha256-identical to the testnet registry (7,790 bytes) and the source published on
`hsk.blockscout.com` (`Pass - Verified`, 12,368 chars) is byte-identical to `forge flatten` of
this repo's `contracts/src/MeteredSettlementRegistry.sol` — same Solc 0.8.30, optimizer 200
runs, plain codegen, evm=osaka. Verification recipe + the IPv6 rate-limit workaround:
`docs/MAINNET.md`. Settlement token on mainnet: bridged USDT
`0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029` (6 decimals, live supply 1,172,851 USDT). The
registry is chain-agnostic by design — the EIP-712 domain pins the *token* chain, not the
registry's own — so the same contract audits USDC/USDT on Sepolia, HSK Chain, Base, Arbitrum
or BSC without a rewrite. `script/deploy_hsk.sh` reproduces the testnet deploy;
`script/deploy_mainnet.sh` stays guarded for any re-deploy (refuses unless the RPC answers
chainId 177, requires `CONFIRM=mainnet`, preflight-reserves 2.2M gas against a measured spend
of 0.98 HSK = deploy 1,737,643 gas + 3 settled ticks 231,150 gas at the live 500 gwei).

## Tech stack

Solidity 0.8.30 (Foundry, optimizer 200 runs, plain codegen so the explorer verifies it),
Python 3.14 (web3.py 8), HSP Agentic Payment MCP (streamable-HTTP JSON-RPC), EIP-3009 /
EIP-712 / Permit2, anvil, Circle USDC (Sepolia during the hackathon, HSK Chain after).

## Links

- **Repo (public): https://github.com/sopiahusen42/tickrail** — CI green on every push
  (16 forge tests + local anvil E2E: [actions](https://github.com/sopiahusen42/tickrail/actions))
- **Release v1.0.0 (artifacts freeze):**
  https://github.com/sopiahusen42/tickrail/releases/tag/v1.0.0
- Mirror archive (no-login fallback, sha256-verified):
  `https://x0.at/8Zfc.bundle` (`git clone` → real repo) · `https://x0.at/f5Lu.zip` · `https://x0.at/QI2P.gz`
- Registry (verified): `https://testnet-explorer.hskchain.net/address/0xAD4a75ac13FD1bff4cd54aE1F168E4Dc25ae1501`
- Deploy tx: `https://testnet-explorer.hskchain.net/tx/0x04730962c87cfeb4fca04b365b62033e1696ab995cd5044dcb67625009944037`
- Demo token (verified): `https://testnet-explorer.hskchain.net/address/0xaf50eFc707E40458929D58a67F708B2bC717dD05`
- **MAINNET (chainId 177)**: registry `0xe8731741d653c2DD340B0e330356F79a499a397e` —
  `https://hsk.blockscout.com/address/0xe8731741d653c2DD340B0e330356F79a499a397e`,
  deploy tx `https://hsk.blockscout.com/tx/0xc5b337bcb5cb5ebff3176d9218c5a9513d8dc0d9dedc3477ae6745760a91e0af`
  (status 0x1, gasUsed 1,737,643 — identical to testnet; same bytecode). Details: `docs/MAINNET.md`
- Live demo transcript: `docs/TESTNET_TRANSCRIPT.txt` in repo
- Anvil demo transcript: `docs/DEMO_TRANSCRIPT.txt` in repo
- SPEC: `docs/SPEC.md` in repo
- Demo GIF: `docs/tickrail_demo.gif` (rendered from the live testnet transcript)

## Field-by-field cheatsheet for the DoraHacks form

| Field | Value |
|---|---|
| Hackathon | HSK Chain Horizon Hackathon · Seoul |
| Track | 2 — Agent Payments & A2A Settlement |
| Project name | Tickrail |
| Short description | Metered A2A settlement on HSK Chain: reusable HSP mandates with per-tick on-chain cryptographic verification. |
| Keywords/tags | HSP, A2A, x402, EIP-712, EIP-3009, metering, DeFi, AI agents |
| Is this your first time? | (answer per account) |
| Repo URL | GitHub link (public) |
| Demo | transcript + GIF/video link |
| Mainnet status | **DEPLOYED** on HSK Chain 177: registry `0xe8731741d653c2DD340B0e330356F79a499a397e`, source verified on `hsk.blockscout.com` |
