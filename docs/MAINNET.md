# Tickrail on HSK Chain MAINNET (chainId 177)

Deployed 2026-11-30 (UTC) with `script/deploy_mainnet.sh` — same source, same
compiler settings (Solc 0.8.30, optimizer 200 runs, plain codegen), same
`MeteredSettlementRegistry` bytecode as the testnet deployment.

| item | value |
|---|---|
| Registry | `0xe8731741d653c2DD340B0e330356F79a499a397e` |
| Deploy tx | `0xc5b337bcb5cb5ebff3176d9218c5a9513d8dc0d9dedc3477ae6745760a91e0af` |
| Receipt | status 0x1, gasUsed 1,737,643 (= testnet measured, byte-identical), block 30,859,335 |
| Gas fee (measured) | **0.869316112 HSK** total = 0.868823237643 execution (1,737,643 × 500.001 gwei) + 0.000492874357 L1 data-availability (`l1Fee` in the receipt — 177 is an OP-stack chain) ≈ $0.07 |
| Deployer | `0xC5F6277689b56d9fe0d76Dd7eBFBec95DF54873C` |
| Funding | top-up 11.384 HSK, tx `0xe329c38eadf2af075804dec2f47a79abfabc5a4caf1e6f37492507f2b6388d30` (block 30,859,291, 2026-11-30T19:08:37Z) — the deployer's only outbound tx is the deploy (nonce 0), so 11.384 − 0.869316112 = **10.514683888 HSK**, matching the live `eth_getBalance` |
| RPC | `https://mainnet.hsk.xyz` |
| Explorer | `https://hsk.blockscout.com/address/0xe8731741d653c2DD340B0e330356F79a499a397e` (`explorer.hsk.xyz` 301-redirects here) |
| Verification | **Pass - Verified** (public source, 12,368 chars flattened) — `checkverifystatus` guid `e8731741d653c2dd340b0e330356f79a499a397e6b0dcdfd` |

Recipe that actually worked (foundry's `forge verify-contract` kept hitting the
explorer's IPv6 rate-limit bucket; the free-tier IPv4 bucket answers fine, and this
Blockscout only accepts `codeformat=solidity-single-file` on the v1 endpoint):

```
cd contracts
forge flatten src/MeteredSettlementRegistry.sol > /tmp/flat_registry.sol
curl -4 -s -X POST 'https://hsk.blockscout.com/api' \
  --data-urlencode 'module=contract' \
  --data-urlencode 'action=verifysourcecode' \
  --data-urlencode 'codeformat=solidity-single-file' \
  --data-urlencode 'contractaddress=0xe8731741d653c2DD340B0e330356F79a499a397e' \
  --data-urlencode 'contractname=MeteredSettlementRegistry' \
  --data-urlencode 'compilerversion=v0.8.30+commit.73712a01' \
  --data-urlencode 'sourceCode@/tmp/flat_registry.sol' \
  --data-urlencode 'optimizationUsed=1' \
  --data-urlencode 'runs=200' \
  --data-urlencode 'evmversion=osaka' \
  --data-urlencode 'licenseType=3' \
  --data-urlencode 'apikey=any'
# -> {"message":"OK","result":"<guid>","status":"1"}
curl -4 -s "https://hsk.blockscout.com/api?module=contract&action=checkverifystatus&guid=<guid>&apikey=any"
# -> "Pass - Verified"
```

## Why mainnet matters for this hackathon

The HSK Chain Horizon rules state that projects without a mainnet deployment
automatically lose eligibility for demo selection, and winners must have
deployed on mainnet to claim prizes. The testnet run (chainId 133, see
`docs/TESTNET_TRANSCRIPT.txt`) is the functional proof — 16 tests, live E2E,
three settled ticks, three blocked attacks. This mainnet deployment is the
same contract meeting that eligibility gate.

## Settlement token on mainnet

USDT on HashKey Chain mainnet is the bridged token
`0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029` (6 decimals, verified live via
`decimals()`/`totalSupply()` RPC calls: supply 1,172,851 USDT). The registry
is token-agnostic (EIP-3009 `transferWithAuthorization` + Permit2, any
ERC-20), so the demo's MockUSDC on testnet maps 1:1 to real USDT here.
