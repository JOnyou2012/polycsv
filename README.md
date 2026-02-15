# polycsv

Export any Polymarket user's trading activity to a CSV file. No API key or private key needed — just a wallet address.

## Output columns

| Column | Description |
|---|---|
| `timestamp` | Date and time of trade |
| `market_title` | Market question |
| `market_category` | Category (crypto, politics, sports, etc.) |
| `outcome` | What you bet on (Yes/No or option name) |
| `action` | Buy or Sell |
| `shares` | Number of shares |
| `price` | Price per share (0–1) |
| `cost` | Total spent/received |
| `market_close_date` | When market resolves |
| `resolved` | Yes/No |
| `won` | Yes/No/Pending |
| `profit_loss` | Profit or loss (if resolved) |

## Setup

```bash
pip install -r requirements.txt
```

## Usage

```bash
# Export all trades for a wallet address
python export_trades.py 0xYourWalletAddress

# Only trades between two dates
python export_trades.py 0xAddr --start 2025-01-01 --end 2025-06-30

# Custom output filename
python export_trades.py 0xAddr -o my_trades.csv
```

## How it works

1. Fetches the user's trade history from the public [Polymarket CLOB API](https://docs.polymarket.com/) (no auth required)
2. Enriches each trade with market metadata (title, category, resolution) from the [Gamma API](https://gamma-api.polymarket.com)
3. Computes win/loss and profit/loss for resolved markets
4. Writes everything to a CSV file
