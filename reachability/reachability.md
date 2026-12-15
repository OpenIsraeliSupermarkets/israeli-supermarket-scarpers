# Scraper reachability: Israel vs outside Israel

Generated 2026-12-15T02:55:41.548472+02:00.
Outside Israel: GitHub-hosted ubuntu-24.04 runner.
Israel: self-hosted CI runner in Israel.

**26 of 33** chains could download a file from outside Israel.
From Israel: 30 of 33. Geo-blocked (work in Israel only): 4. Failing in Israel too: 3. No files, expected: 0.

| Chain | Israel | Outside Israel | Verdict |
|---|---|---|---|
| HAZI_HINAM | ✅ reachable | ⛔ blocked (LISTING_FAILED HaziHinam (temporary:unknown): ConnectionError: Response for https://shop.hazi-hinam.co.il/Prices?d=2026-12-15&t=null&f=null, returned with status 403. The next scrape lists again.) | **geo-blocked** |
| NETIV_HASED | ✅ reachable | ⛔ blocked (LISTING_FAILED NetivHased (temporary:unknown): ConnectionError: Response for https://app.netiv-hesed.com/?Date=2026-12-15, returned with status 403. The next scrape lists again.) | **geo-blocked** |
| SUPER_PHARM | ✅ reachable | ⚠️ error (LISTING_FAILED SuperPharm (temporary:unknown): ConnectionError: Response for http://prices.super-pharm.co.il/?, returned with status 247. The next scrape lists again.) | **geo-blocked** |
| YAYNO_BITAN_AND_CARREFOUR | ✅ reachable | ⛔ blocked (no file within 300s) | **geo-blocked** |
| HET_COHEN_NEW_SOURCE | ⚪ no_files | ⚠️ error (LISTING_FAILED HetCohenNewSource (temporary:host_stalled): ChainTemporarilyDown: API /webapi/api/getbranches {'edi': '7290455000004'}: still failing after a longer retry (host_stalled). The next scrap) | **fails in Israel too** (not geo-blocking) |
| MAHSANI_ASHUK_NEW_SOURCE | ⚪ no_files | ⚠️ error (LISTING_FAILED MahsaniAShukNewSource (temporary:host_stalled): ChainTemporarilyDown: API /webapi/api/getbranches {'edi': '7290661400001'}: still failing after a longer retry (host_stalled). The next s) | **fails in Israel too** (not geo-blocking) |
| VICTORY_NEW_SOURCE | ⚪ no_files | ⚠️ error (LISTING_FAILED VictoryNewSource (temporary:host_stalled): ChainTemporarilyDown: API /webapi/api/getbranches {'edi': '7290696200003'}: still failing after a longer retry (host_stalled). The next scrape) | **fails in Israel too** (not geo-blocking) |
| BAREKET | ✅ reachable | ✅ reachable | works everywhere |
| CITY_MARKET_KIRYATGAT | ✅ reachable | ✅ reachable | works everywhere |
| CITY_MARKET_SHOPS | ✅ reachable | ✅ reachable | works everywhere |
| DOR_ALON | ✅ reachable | ✅ reachable | works everywhere |
| FRESH_MARKET_AND_SUPER_DOSH | ✅ reachable | ✅ reachable | works everywhere |
| GOOD_PHARM | ✅ reachable | ✅ reachable | works everywhere |
| KESHET | ✅ reachable | ✅ reachable | works everywhere |
| KING_STORE | ✅ reachable | ✅ reachable | works everywhere |
| MAAYAN_2000 | ✅ reachable | ✅ reachable | works everywhere |
| MESHMAT_YOSEF_1 | ✅ reachable | ✅ reachable | works everywhere |
| MESHMAT_YOSEF_2 | ✅ reachable | ✅ reachable | works everywhere |
| OSHER_AD | ✅ reachable | ✅ reachable | works everywhere |
| POLIZER | ✅ reachable | ✅ reachable | works everywhere |
| RAMI_LEVY | ✅ reachable | ✅ reachable | works everywhere |
| SALACH_DABACH | ✅ reachable | ✅ reachable | works everywhere |
| SHEFA_BARCART_ASHEM | ✅ reachable | ✅ reachable | works everywhere |
| SHUFERSAL | ✅ reachable | ✅ reachable | works everywhere |
| SHUK_AHIR | ✅ reachable | ✅ reachable | works everywhere |
| STOP_MARKET | ✅ reachable | ✅ reachable | works everywhere |
| SUPER_SAPIR | ✅ reachable | ✅ reachable | works everywhere |
| SUPER_YUDA | ✅ reachable | ✅ reachable | works everywhere |
| TIV_TAAM | ✅ reachable | ✅ reachable | works everywhere |
| WOLT | ✅ reachable | ✅ reachable | works everywhere |
| YELLOW | ✅ reachable | ✅ reachable | works everywhere |
| YOHANANOF | ✅ reachable | ✅ reachable | works everywhere |
| ZOL_VEBEGADOL | ✅ reachable | ✅ reachable | works everywhere |
