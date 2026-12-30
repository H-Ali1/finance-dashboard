# Changelog

Home Assistant shows this when an update is available. Releases are added
automatically by the CI workflow.

## 1.1.12

- Projection uses only what's known; Spending pace chart removed (#29)

## 1.1.11

- Budgets that learn from your spending, with weekly and month-end reports (#20)

## 1.1.10

- Projection counts each bill once, and averages use full months (#28)

## 1.1.9

- Monthly spending report, with checks on the totals (#19)
- Smarter rules, and categories learned from your choices (#18)

## 1.1.8

- Recognise transfers between your own banks marked internal (#14)

## 1.1.7

- Sync only new data; never store or count the same transaction twice (#12)

## 1.1.6

- Income by source, with refunds and own transfers left out (#11)

## 1.1.5

- Rent is a recurring bill, never an unusual payment (#10)

## 1.1.4

- Better automatic categorisation, and categorise a merchant in one step (#9)

## 1.1.3

- Pull requests only: lint, secret scan, auto-merge and CodeRabbit (#7)

## 1.1.2

- TrueLayer connector for HSBC, Amex and other UK banks
- Starling: read transaction history in windows Starling accepts

## 1.1.1

- Trading 212 key + secret, second account; safer statement imports

## 1.1.0

- First release from GitHub, with images built and tested by CI.
- Restarts itself when unhealthy, retries failed syncs, backs up daily, and
  recovers from a damaged database.
- Versioned database migrations, current dependencies, automated tests.
