#!/usr/bin/env bash
# Deploy MeteredSettlementRegistry to HSK Chain Testnet (chain id 133).
# Usage:  HSK_DEPLOYER_PK=<0x throwaway key> ./script/deploy_hsk.sh
# Preflight: eth_chainId must be 0x85 and the deployer must hold >= 0.01 HSK gas.
set -euo pipefail

RPC="${HSK_RPC:-https://testnet.hsk.xyz}"
CHAIN_ID="${HSK_CHAIN_ID:-133}"
PK="${HSK_DEPLOYER_PK:?set HSK_DEPLOYER_PK to the throwaway deployer key}"

cd "$(dirname "$0")/../contracts"

echo "[preflight] $RPC chain id:"
CID=$(curl -s -X POST -H 'Content-Type: application/json' \
  --data '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}' "$RPC" \
  | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["result"],16))')
echo "  chain_id=$CID"
[ "$CID" = "$CHAIN_ID" ] || { echo "ABORT: RPC is not chain $CHAIN_ID"; exit 1; }

ADDR=$(cast wallet address --private-key "$PK")
BAL=$(curl -s -X POST -H 'Content-Type: application/json' \
  --data "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_getBalance\",\"params\":[\"$ADDR\",\"latest\"]}" "$RPC" \
  | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["result"],16)/1e18)')
echo "[preflight] deployer $ADDR balance: ${BAL} HSK"
python3 -c "import sys; sys.exit(0 if float('$BAL') >= 0.01 else 1)" \
  || { echo "ABORT: need >= 0.01 HSK gas — top up at https://faucet.hsk.xyz"; exit 1; }

GAS_PRICE=$(curl -s -X POST -H 'Content-Type: application/json' \
  --data '{"jsonrpc":"2.0","id":1,"method":"eth_gasPrice","params":[]}' "$RPC" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"])')
echo "[deploy] broadcasting with gasPrice=$GAS_PRICE ..."

OUT=$(forge create src/MeteredSettlementRegistry.sol:MeteredSettlementRegistry \
  --rpc-url "$RPC" --private-key "$PK" --legacy --gas-price "$GAS_PRICE" --broadcast)
echo "$OUT"
CONTRACT=$(printf '%s\n' "$OUT" | sed -n 's/^Deployed to: *//p' | head -1)
TXHASH=$(printf '%s\n' "$OUT" | sed -n 's/^Transaction hash: *//p' | head -1)
echo "[deploy] MeteredSettlementRegistry = $CONTRACT"
echo "[deploy] tx = $TXHASH"
echo "[verify]  https://testnet-explorer.hskchain.net/address/$CONTRACT"
