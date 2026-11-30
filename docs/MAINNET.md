# Tickrail on HSK Chain MAINNET (chainId 177)

Deployed 2026-11-30 (UTC) with `script/deploy_mainnet.sh` — same source, same
compiler settings (Solc 0.8.30, optimizer 200 runs, plain codegen), same
`MeteredSettlementRegistry` bytecode as the testnet deployment.

| item | value |
|---|---|
| Registry | `0xe8731741d653c2DD340B0e330356F79a499a397e` |
| Deploy tx | `0xc5b337bcb5cb5ebff3176d9218c5a9513d8dc0d9dedc3477ae6745760a91e0af` |
| Receipt | status 0x1, gasUsed 1,737,643 (= testnet measured, byte-identical), block 30,859,335 |
| Gas fee | 0.8688 HSK @ 500.001 gwei (~$0.07 at HSK ~$0.08) |
| Deployer | `0xC5F6277689b56d9fe0d76Dd7eBFBec95DF54873C` |
| RPC | `https://mainnet.hsk.xyz` |
| Explorer | `https://explorer.hsk.xyz/address/0xe8731741d653c2DD340B0e330356F79a499a397e` |

Verification on the Blockscout explorer (source, `--flatten`) is in progress;
the explorer's free API tier rate-limits `verifysourcecode` submissions. The
recipe that works once quota resets:

```
cd contracts
forge verify-contract 0xe8731741d653c2DD340B0e330356F79a499a397e \
  MeteredSettlementRegistry \
  --verifier-url 'https://explorer.hsk.xyz/api?' \
  --etherscan-api-key 'any' --flatten --watch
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
