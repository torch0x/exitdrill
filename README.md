# ExitDrill

[![CI](https://github.com/torch0x/exitdrill/actions/workflows/ci.yml/badge.svg)](https://github.com/torch0x/exitdrill/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)

> **Don't just measure what a vault holds. Test what users can actually withdraw.**

ExitDrill is an open-source engineering framework for reproducible liquidity stress testing and economic risk simulation of DeFi vaults on Ethereum Mainnet (initial protocol integration: **Yearn V3**).

Traditional TVL dashboards report total assets under management, not executable exit liquidity. In multi-strategy vaults, capital may sit in strategies outside the default withdrawal queue, be locked in illiquid positions (e.g. Pendle PTs or cross-chain compounders), or carry unrealized losses. ExitDrill inspects pinned historical on-chain state, reconciles strategy debt to 1 wei, models static withdrawal waterfalls, and is built to pair static analysis with local Foundry Mainnet fork execution.

---

## Architecture & Engineering Principles

- **Strict Protocol Boundary (AST-enforced):**
  Protocol-independent ERC-20 / ERC-4626 infrastructure lives in `src/exitdrill/` (`rpc.py`, `logs.py`, `inspector.py`, `abi/`, `models/`, `exceptions.py`, `validation.py`) and never imports from `src/exitdrill/protocols/`. Protocol-specific state (`totalIdle`, `totalDebt`, `default_queue`, `StrategyChanged`, withdrawal waterfall rules) lives strictly under `src/exitdrill/protocols/yearn_v3/`.
- **Immutable State Snapshots:** All models and reports are `@dataclass(frozen=True, slots=True)` — hashable, comparable, and safe to share across analysis and simulation stages.
- **Exact Integer Accounting:** All financial amounts use arbitrary-precision Python `int` (raw token base units) and conservative floor-rounded integer basis points (`bps`, `10_000 == 100.00%`). Floating-point types are never used for financial state.
- **Deterministic Historical Pinning:** Every `eth_call`, `eth_getCode`, `eth_getLogs`, and `eth_getBlockByNumber` request is pinned to an explicit `block_identifier`.

```text
src/exitdrill/
├── cli.py                   # Read-only CLI entrypoint (composition root: `exitdrill`)
├── rpc.py                   # Async Web3 client & pinned BlockContext retrieval
├── logs.py                  # eth_getCode deployment binary search & adaptive chunked eth_getLogs
├── inspector.py             # Concurrent 2-wave ERC-20, ERC-4626 vault & position inspectors
├── exceptions.py            # Structured domain exceptions (no RPC URL leaks)
├── validation.py            # Shared EIP-55 address, block, decimals & uint validation
├── abi/                     # Composable ERC-20 and ERC-4626 contract ABIs
├── models/                  # Protocol-independent snapshots, to_bps & withdrawal waterfall models
└── protocols/
    └── yearn_v3/
        ├── abi.py           # Yearn V3 Vault ABI + StrategyChanged event & Vyper bitmask constants
        ├── models.py        # Vault, strategy, discovery, liquidity report & LiquidityRiskFlag
        ├── inspector.py     # Concurrent Yearn V3 vault & bounded-concurrency batch strategy inspector
        ├── discovery.py     # Full-history StrategyChanged discovery + on-chain activation verification
        └── analysis.py      # Pure RPC-free liquidity analyzer & static withdrawal waterfall estimator
scripts/
├── inspect_vault.py         # Thin wrapper delegating to `exitdrill.cli:main`
└── benchmark_inspector.py   # Sequential vs concurrent RPC latency benchmark
```

---

## Quickstart

### Prerequisites

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)
- An Ethereum Mainnet archive RPC endpoint (`ETH_RPC_URL`), plus an optional endpoint supporting wide `eth_getLogs` ranges (`ETH_LOGS_RPC_URL`, e.g. `>= 10,000` blocks per request) for full-history strategy discovery.

### Setup

```bash
uv sync
cp .env.example .env
# Edit .env and set ETH_RPC_URL (and optionally ETH_LOGS_RPC_URL)
```

### Inspect a Yearn V3 Vault (CLI)

Fast mode (`default_queue` only, uses `ETH_RPC_URL`):

```bash
uv run --env-file .env exitdrill \
  --vault 0x696d02Db93291651ED510704c9b286841d506987 \
  --block 26177300
```

Full discovery mode (scans `StrategyChanged` logs using `ETH_LOGS_RPC_URL` if set, reconciles 100% of vault debt):

```bash
uv run --env-file .env exitdrill \
  --vault 0x696d02Db93291651ED510704c9b286841d506987 \
  --block 26177300 \
  --discover \
  --from-block 24271831 \
  --chunk-size 10000 \
  --logs-concurrency 2
```

*(You can also invoke the equivalent wrapper script via `uv run --env-file .env python scripts/inspect_vault.py ...`.)*

### Run Benchmarks, Linters & Tests

```bash
# Format and lint
uv run ruff format . && uv run ruff check .

# Unit tests (offline, < 1s)
uv run pytest tests/unit -v

# Fast Mainnet integration tests (excludes long-running full-history log scans)
uv run --env-file .env pytest tests/integration -m "not slow" -v

# Full Mainnet integration test suite (including full-history log discovery)
uv run --env-file .env pytest tests/integration -v

# RPC concurrency latency benchmark
uv run --env-file .env python scripts/benchmark_inspector.py --runs 3
```

---

## Live Mainnet Example (`yvUSD` at Block `26,177,300`)

Running `exitdrill --discover` on Yearn USD yVault (`0x696d02Db93291651ED510704c9b286841d506987`) at historical block `26,177,300` discovers all **17 active** and **15 revoked** strategies, reconciles `11,601,729.696164 USDC` of strategy debt to **1 wei**, and surfaces both **24.20% off-queue debt** and **1.92M USDC of locked debt** across Katana and Pendle PT strategies:

```text
=== ExitDrill Yearn V3 Liquidity Report ===
Vault:             USD yVault (yvUSD) | 0x696d02Db93291651ED510704c9b286841d506987
Protocol:          Yearn V3 (apiVersion 3.0.4) | use_default_queue=True
Underlying Asset:  USD Coin (USDC, 6 decimals) | 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48
Pinned Block:      26,177,300 | timestamp=1791819047 | hash=0xb7c5d66e4567b24861a696b719bf82db80db9d609510eb970e177ac850bd6d46
Inspection Mode:   full discovery (from block 24,271,831)

--- Liquidity Tiers & Accounting ---
Total Assets:                        11,601,729.696164 USDC
Tier 0 (Total Idle):                          0.000000 USDC  (0.00%)
Total Vault Debt:                    11,601,729.696164 USDC
  Discovered Debt:                   11,601,729.696164 USDC
  Unaccounted Debt:                           0.000000 USDC  (reconciled=YES)
  Vault Accounting Gap:                       0.000000 USDC
Tier 1 (Default Path Liq.):           8,793,551.340252 USDC  (75.79% of assets)
  Queue Debt / Locked:                8,793,551.340252 USDC  / 0.000000 USDC
Tier 2 (Off-Queue Debt):              2,808,178.355912 USDC  (24.20% of debt)
  Off-Queue Withdr. / Locked:           888,356.813806 USDC  / 1,919,821.542106 USDC
Total Est. Withdrawable:              9,681,908.154058 USDC  (83.45% of assets)
Total Locked Debt:                    1,919,821.542106 USDC
Total Unrealized PnL:                    +5,975.207379 USDC

--- Strategies (17 inspected: 6 queue, 11 off-queue) ---
Slot   Act Strategy                                           Debt         Est.Withdr           Locked       Unreal.PnL    Wdr%    Shr%
---------------------------------------------------------------------------------------------------------------------------------------
Q[0]   yes USDC To sUSDS Depos... (0xdA2f..Cd8D)     731,048.220403     731,048.220403         0.000000         0.000000 100.00% 100.00%
Q[1]   yes USDC To Spark USDS ... (0x9e0A..675b)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
Q[2]   yes Morpho Yearn OG USD... (0x0e29..e626)   7,060,864.114458   7,060,864.114458         0.000000    +4,494.678396 100.00%  95.08%
Q[3]   yes Base Yearn Morpho O... (0x9082..Fb20)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
Q[4]   yes sIUSD/USDC Morpho L... (0xF0FE..6741)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
Q[5]   yes USDC to Grove USDS ... (0xcaDf..1e6e)   1,001,639.005391   1,001,639.005391         0.000000         0.000000 100.00% 100.00%
OFF    yes USD3 Pendle PT Maxi (0x4C0e..234b)             0.000000           0.000000         0.000000         0.000000     n/a   0.00%
OFF    yes syrupUSDC/USDC Morp... (0xF28D..A442)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
OFF    yes Arbitrum syrupUSDC/... (0x2F56..D179)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
OFF    yes Katana yvUSDC Compo... (0xc5b1..a27C)     929,596.853321           0.000001   929,596.853320         0.000000   0.00% 100.00%
OFF    yes Morpho V2 Sentora P... (0x3D24..9490)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
OFF    yes Morpho V2 Sentora R... (0xE0be..C7B2)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
OFF    yes wOUSD/USDC Morpho L... (0x8C82..Ce15)           0.000000           0.000000         0.000000         0.000000     n/a     n/a
OFF    yes stcUSD/USDC Pawn Br... (0xd362..0986)     888,356.813805     888,356.813805         0.000000      +556.435615 100.00% 100.00%
OFF    yes sUSDS Pendle PT Maxi (0x2dF6..4142)      580,745.285430           0.000000   580,745.285430      +476.941070   0.00%  99.99%
OFF    yes USD3 Pendle PT Maxi (0x62eb..B438)       409,479.403356           0.000000   409,479.403356      +447.152298   0.00% 100.00%
OFF    yes USDC to ysyBOLD Con... (0x7297..4596)           0.000000           0.000000         0.000000         0.000000     n/a   0.00%

--- Risk Flags & Anomalies ---
Risk Flags: zero_idle, off_queue_debt, locked_strategy_debt
Discovery:  17 active (11 off-queue), 15 revoked, 0 inactive in queue

--- Static Withdrawal Waterfall (Default Path) ---
 Exit           Requested         From Idle           Fulfilled           Shortfall  Status     Steps
------------------------------------------------------------------------------------------------------------------------
  10%    1,160,172.969616          0.000000    1,160,172.969616            0.000000  COVERED    0xdA2f..Cd8D:731,048.220403, 0x0e29..e626:429,124.749213
  50%    5,800,864.848082          0.000000    5,800,864.848082            0.000000  COVERED    0xdA2f..Cd8D:731,048.220403, 0x0e29..e626:5,069,816.627679
 100%   11,601,729.696164          0.000000    8,793,551.340252    2,808,178.355912  SHORTFALL  0xdA2f..Cd8D:731,048.220403, 0x0e29..e626:7,060,864.114458, 0xcaDf..1e6e:1,001,639.005391
```

---

## RPC Concurrency Benchmarks

Measured on Ethereum Mainnet against Yearn USD yVault (`0x696d...987`) at block `26,177,300` using `scripts/benchmark_inspector.py` (1 warm-up + alternating sequential/concurrent execution order):

| Inspector | RPC Calls | Sequential Median | Concurrent Median | Speedup |
| --- | ---: | ---: | ---: | ---: |
| ERC-4626 Vault (2 waves) | 10 | 11,136.6 ms | 2,505.8 ms | **4.44x** |
| Yearn V3 Vault (2 waves, 0 extra RTTs) | 15 | 17,177.9 ms | 2,469.9 ms | **6.95x** |
| Yearn V3 Strategies (6 strategies, `max_concurrency=3`) | 63 | 75,664.3 ms | 5,131.5 ms | **14.75x** |

---

## Roadmap

- [x] Asynchronous Ethereum RPC client & pinned block context
- [x] Composable ERC-20, ERC-4626 & Yearn V3 contract ABIs
- [x] Concurrent historical vault & ERC-4626 position / strategy inspection
- [x] Full-history Yearn V3 strategy discovery (`eth_getCode` binary search + adaptive chunked `eth_getLogs`)
- [x] Deterministic liquidity analysis, debt reconciliation, risk flags & static withdrawal waterfall
- [x] Architecture boundary checks, end-to-end pipeline & multi-vault/multi-block Mainnet validation, CLI report
- [ ] **Next:** Foundry Mainnet fork execution environment
- [ ] Single-user withdrawal simulation against deployed contracts
- [ ] Sequential multi-user withdrawal stress testing
- [ ] Scenario comparison & stress-test reporting

---

## References

- [Yearn yvUSD Risk Assessment](https://github.com/yearn/risk-score/blob/master/reports/report/yearn-yvusd.md)
- [Cecuro AI — Yearn V3 Protocol Review](https://cecuro.ai/reports/yearn-finance-protocol-review.pdf)
- [EIP-4626: Tokenized Vaults](https://eips.ethereum.org/EIPS/eip-4626)

---

## License

ExitDrill is licensed under the [MIT License](LICENSE).
