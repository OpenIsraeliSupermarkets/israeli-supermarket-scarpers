# Product: israeli-supermarket-scarpers

**Status:** first draft, Dec 28, written from the repo's README and what is
known of the system; Sefi corrects it. **Kept by:** the releaser, at each
release, from the product-manager's decision on the issue (see root's
`product/vision.md`, "Product docs"). A bug is a promise below that doesn't
hold; anything else is a feature.

## Customers

| Customer | Reaches it through | What they rely on |
|---|---|---|
| The data fetcher (daily-publish-supermarket-data, parent service) | the PyPI package `il-supermarket-scraper` | today's files for every chain, with stable file names |
| Developers outside the project | PyPI and Docker | a scraper for every chain on the gov.il list |

## What it promises

- **Coverage:** a scraper for every chain listed on gov.il's price-transparency page; the exception is a chain whose site is down or changed, which the daily test run shows.
- **Daily check:** the test suite runs every day against the live sites; the exception is Bareket and Quik, which are flaky and don't fail the run.
- **Where it runs:** from a host in Israel; the exception is the chains the weekly reachability report shows as reachable from abroad.
- **Two sources:** where a chain has a legacy and a new source (Victory, Mahsani Ashuk), both are offered, as `_NEW_SOURCE` variants.

## Changed

| Date | Issue | What changed for the customer |
|---|---|---|
| 2026-12-28 | first draft | none: this describes what runs today |
