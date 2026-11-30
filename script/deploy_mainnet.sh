#!/usr/bin/env bash
# Deploy Tickrail's MeteredSettlementRegistry to HSK Chain MAINNET (chainId 177).
#
# Why this exists: the hackathon rules state "Projects without a mainnet
# deployment automatically lose eligibility for demo selection". The testnet
# deployment (chainId 133) proves the mechanism; this script is the one-command
# path to mainnet once the deployer wallet holds a little real HSK for gas.
#
# Cost, MEASURED 2026-11-30 (not an estimate): registry deploy gasUsed = 1,737,643
# on testnet 133 (tx 0x04730962...4037, status 0x1); the 3 settled tick txs used
# 88,454 + 71,342 + 71,354 = 231,150 gas; mainnet 177 live eth_gasPrice = 500.001 gwei.
#   deploy        1,737,643 gas * 500 gwei = 0.8688 HSK  (+0.0005 L1 DA fee => 0.8693 measured)
#   +3 settlements  231,150 gas * 500 gwei = 0.1156 HSK
#   => 1,968,793 gas total               = 0.9844 HSK ~= $0.079 at HSK $0.0801
#      (CoinGecko hashkey-ecopoints, 2026-11-30). A $5 top-up is ~10x headroom.
# The preflight below reserves 2.2M gas, not the 1.3M an older draft used -- 1.3M is
# BELOW the measured 1.74M deploy, so a thin wallet could pass the gate and then fail
# mid-broadcast.
#
# Usage:
#   export HSK_MAINNET_DEPLOYER_PK=0x...   # wallet with real HSK on mainnet 177
#   ./script/deploy_mainnet.sh
#
# Safety rails (deliberately stricter than the testnet script):
#   - refuses to run unless RPC answers chainId 177
#   - prints the exact spend and requires the word "mainnet" as $CONFIRM
#   - never logs the private key; expects it via env, not argv
set -euo pipefail

RPC="${HSK_RPC:-https://mainnet.hsk.xyz}"
EXPLORER="https://hsk.blockscout.com"   # explorer.hsk.xyz 301-redirects here
CONFIRM="${CONFIRM:-}"

command -v forge >/dev/null || { echo "forge not found"; exit 1; }
: "${HSK_MAINNET_DEPLOYER_PK:?set HSK_MAINNET_DEPLOYER_PK to the mainnet deployer key (env only)}"

cid=$(curl -s -m 20 -X POST "$RPC" -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}' \
  | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["result"],16))')
[ "$cid" = "177" ] || { echo "REFUSED: $RPC answers chainId=$cid, expected 177 (mainnet)"; exit 1; }

addr=$(cast wallet address --private-key "$HSK_MAINNET_DEPLOYER_PK")
bal=$(curl -s -m 20 -X POST "$RPC" -H 'content-type: application/json' \
  -d "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"eth_getBalance\",\"params\":[\"$addr\",\"latest\"]}" \
  | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["result"],16)/1e18)')
gp=$(curl -s -m 20 -X POST "$RPC" -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":3,"method":"eth_gasPrice","params":[]}' \
  | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["result"],16))')

echo "== HSK MAINNET deploy preflight =="
echo "RPC:       $RPC  (chainId $cid)"
echo "deployer:  $addr  balance: $bal HSK"
echo "gas price: $gp wei"
python3 - "$bal" "$gp" <<'PY'
import sys
bal, gp = float(sys.argv[1]), int(sys.argv[2])
RESERVE_GAS = 2_200_000          # measured deploy 1,737,643 gas + ~26% margin
need = RESERVE_GAS * gp / 1e18
print(f"est. cost: {need:.6f} HSK ({RESERVE_GAS/1e6:.1f}M gas reserve; measured deploy = 1,737,643 gas)")
if bal < need:
    print(f"REFUSED: balance {bal:.6f} HSK < {need:.6f} HSK needed for gas. Fund the deployer first.")
    sys.exit(1)
PY

if [ "$CONFIRM" != "mainnet" ]; then
  echo; echo "This spends REAL money on MAINNET."
  echo "Re-run with:  CONFIRM=mainnet ./script/deploy_mainnet.sh"
  exit 2
fi

cd "$(dirname "$0")/../contracts"
out=$(forge create src/MeteredSettlementRegistry.sol:MeteredSettlementRegistry \
  --rpc-url "$RPC" --private-key "$HSK_MAINNET_DEPLOYER_PK" --legacy --broadcast 2>&1)
echo "$out"
echo "$out" | sed -nE 's/^Deployed to: (.*)$/\1/p' | tee /tmp/tickrail_mainnet_registry.txt
echo "verify on $EXPLORER, then run the same forge verify-contract recipe (--flatten, plain codegen) with --chain 177"
