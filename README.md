# SX.bet Football (Soccer) 5-Point Tactical & Formation Bot (`sxtry`)

OrderBook V3 (`https://api.sx.bet`) football betting engine for **Soccer (`sportId: 5`)** built around **Tactics**, **Formations**, and a **5-Point Strategy Rule Engine**.

---

## SX.bet API Configuration (Highlighted)

> **Mainnet OrderBook V3 (`OBv3`) — Ready to Test**
>
> - **Base URL:** `https://api.sx.bet`
> - **Auth Header:** `x-sx-api-key` *(legacy `x-api-key` is deprecated)*
> - **API Key:**
>   ```text
>   vVzlPWawSieQtqLRiaDzdbPFLLKnNCTnfKhBjADQKNwgWEgOZskAsAPCtdXwcqqc
>   ```
> - **Linked Account Address (`sub`):** `0x66A06fA03BE98383fe4F73a5f1783332CAC0F5A0`
> - **Chain ID:** `4162` (SX Rollup Mainnet)
> - **Settlement Asset:** `USDC` (`0x6629Ce1Cf35Cc1329ebB4F63202F3f197b3F050B`, `6` decimals)
> - **Verifying Contract (`OBv3 Escrow`):** `0x890482680C3a0116aBB003B17e7D694D13a6c1eB`
> - **Minimum Bet Size:** `1 USDC` (`1000000` base units)
> - **Odds Ladder Step Size:** `125` (`step = 125 * 10^15`)
> - **Sport ID:** `5` (`Soccer`)

### Verified SX.bet OBv3 Endpoints

| Purpose | Method & Endpoint | Auth Required |
|---|---|---|
| Account V3 Balance | `GET https://api.sx.bet/user/balance-v3` | `x-sx-api-key` |
| Realtime WebSocket Token | `GET https://api.sx.bet/user/realtime-token-v3/api-key` | `x-sx-api-key` |
| OBv3 Metadata (EIP-712 domain, limits) | `GET https://api.sx.bet/metadata/obv3` | Public / Key |
| Active Soccer Markets | `GET https://api.sx.bet/markets/active?sportIds=5&pageSize=100` | Public / Key |
| Live Market Orderbook Snapshot | `GET https://api.sx.bet/orderbook-v3/snapshot/market?marketHash=<hash>&showTakerPerspective=true` | Public / Key |
| Place Signed OBv3 Order | `POST https://api.sx.bet/orders-v3` | `x-sx-api-key` + EIP-712 Signature |

### Quick cURL Test

```bash
# Check V3 Balance
curl -H "x-sx-api-key: vVzlPWawSieQtqLRiaDzdbPFLLKnNCTnfKhBjADQKNwgWEgOZskAsAPCtdXwcqqc" \
  "https://api.sx.bet/user/balance-v3"

# Check OBv3 Metadata
curl -H "x-sx-api-key: vVzlPWawSieQtqLRiaDzdbPFLLKnNCTnfKhBjADQKNwgWEgOZskAsAPCtdXwcqqc" \
  "https://api.sx.bet/metadata/obv3"

# Fetch Active Soccer Markets
curl -H "x-sx-api-key: vVzlPWawSieQtqLRiaDzdbPFLLKnNCTnfKhBjADQKNwgWEgOZskAsAPCtdXwcqqc" \
  "https://api.sx.bet/markets/active?sportIds=5&pageSize=10"
```

---

## 5-Point Football Strategy Engine

Every match profile defines two foundations for both Home and Away teams:
- **Tactics:** `possession`, `quick_counter`, `long_ball_counter`, `out_wide`, `long_ball`
- **Formations:** normalized to 10 outfield players (e.g. `334` -> `3-3-4`, `442` -> `4-4-2`, `433` -> `4-3-3`)

All 5 rules are evaluated independently per match (multiple bets can trigger on the same fixture):

| # | Condition | Bet Signal |
|---|---|---|
| **1** | Formation `3-3-4` vs `3-3-4` | **Over 8.5 Corners** |
| **2** | Formation `3-3-4` vs `3-3-4` | **Over 3.5 Yellow Cards** |
| **3** | Tactic `Possession` vs `Quick Counter` *(either side)* | **Over 2.5 Goals** |
| **4** | Tactic `Possession` vs `Quick Counter` *(either side)* | **Over 22.5 Total Shots** |
| **5** | Tactic `Long Ball Counter` vs `Out Wide` *(either side)* | **Over 9.5 Corners** |

### Bankroll & League Rules
- **Dynamic Stake Sizing:** **`10%` of total account balance**, with a **`1.00 USDC` floor** whenever `10% < 1.00 USDC` *(e.g. `8.87 USDC` -> `1.00 USDC`, `12.00 USDC` -> `1.20 USDC`, `25.00 USDC` -> `2.50 USDC`)*.
- **Concurrency Limit:** **1 active/running bet at a time** (blocked automatically via `/positions-v3`, `/orders-v3`, and `/user/balance-v3` unless explicitly overridden).
- **League Coverage:** Scans **all available Soccer (`sportId: 5`) leagues worldwide** on SX.bet, not only famous top-tier leagues.

---

## Project Structure

```text
.
├── main.py                  # CLI entry point (check-account, list-markets, analyze, run)
├── config/
│   └── matches.json         # Match tactical & formation profiles
├── src/
│   ├── config.py            # Environment & SX.bet API key configuration
│   ├── models.py            # Tactic, Formation, MatchProfile, BetSignal, SxMarket, OrderBookSnapshot
│   ├── rules.py             # 5-Point Football Strategy Engine
│   ├── market_matcher.py    # Maps BetSignals -> live SX.bet Soccer markets
│   ├── sxbet_client.py      # SX.bet OBv3 REST client + EIP-712 Order signer
│   └── bot.py               # Orchestrator (DRY_RUN by default; --live for real orders)
├── tests/
│   └── test_strategy.py     # Unit tests (rules, normalization, matcher, ladder, EIP-712 signing)
├── .env.example             # Environment config template
└── requirements.txt         # Python dependencies (requests, eth-account)
```

---

## Setup & Usage

```bash
# Install dependencies
pip install -r requirements.txt

# 1. Verify SX.bet OBv3 connection, account address & balance
python3 main.py check-account

# 2. Browse live SX.bet Soccer Over/Under markets
python3 main.py list-markets --totals-only --limit 20

# 3. Evaluate all 5 rules offline against config/matches.json
python3 main.py analyze

# 4. Run full pipeline against live SX.bet markets & orderbooks (safe DRY_RUN mode)
python3 main.py run

# 5. Run unit tests
python3 -m unittest discover -s tests -v
```

### Placing Live Orders (`--live`)

1. Deposit USDC (`>= 1 USDC`) into your SX.bet V3 proxy wallet.
2. Copy `.env.example` to `.env` (gitignored) and set `SXBET_PRIVATE_KEY` to sign OBv3 EIP-712 orders.
3. Run:
   ```bash
   python3 main.py run --live
   ```
