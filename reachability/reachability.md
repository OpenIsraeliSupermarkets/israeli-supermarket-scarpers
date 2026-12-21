# Scraper reachability: Israel vs outside Israel

Generated 2026-12-21T16:39:20.223698+02:00.
Outside Israel: GitHub-hosted ubuntu-24.04 runner.
Israel: self-hosted CI runner in Israel.

**22 of 33** chains could download a file from outside Israel.
From Israel: 29 of 33. Geo-blocked (work in Israel only): 7. Failing in Israel too: 4. No files, expected: 0.

| Chain | Israel | Outside Israel | Verdict |
|---|---|---|---|
| HAZI_HINAM | ✅ reachable | ⛔ blocked (LISTING_FAILED HaziHinam (temporary:unknown): ConnectionError: Response for https://shop.hazi-hinam.co.il/Prices?d=2026-12-21&t=null&f=null, returned with status 403. The next scrape lists again.) | **geo-blocked** |
| HET_COHEN_NEW_SOURCE | ✅ reachable | ⚠️ error (LISTING_FAILED HetCohenNewSource (temporary:host_stalled): ChainTemporarilyDown: API /webapi/api/getbranches {'edi': '7290455000004'}: still failing after a longer retry (host_stalled). The next scrap) | **geo-blocked** |
| MAHSANI_ASHUK_NEW_SOURCE | ✅ reachable | ⚠️ error (LISTING_FAILED MahsaniAShukNewSource (temporary:host_stalled): ChainTemporarilyDown: API /webapi/api/getbranches {'edi': '7290661400001'}: still failing after a longer retry (host_stalled). The next s) | **geo-blocked** |
| NETIV_HASED | ✅ reachable | ⛔ blocked (LISTING_FAILED NetivHased (temporary:unknown): ConnectionError: Response for https://app.netiv-hesed.com/?Date=2026-12-19, returned with status 403. The next scrape lists again.) | **geo-blocked** |
| SUPER_PHARM | ✅ reachable | ⚠️ error (LISTING_FAILED SuperPharm (temporary:unknown): ConnectionError: Response for http://prices.super-pharm.co.il/?, returned with status 247. The next scrape lists again.) | **geo-blocked** |
| VICTORY_NEW_SOURCE | ✅ reachable | ⚠️ error (LISTING_FAILED VictoryNewSource (temporary:host_stalled): ChainTemporarilyDown: API /webapi/api/getbranches {'edi': '7290696200003'}: still failing after a longer retry (host_stalled). The next scrape) | **geo-blocked** |
| YAYNO_BITAN_AND_CARREFOUR | ✅ reachable | ⛔ blocked (no file within 300s) | **geo-blocked** |
| POLIZER | ⚪ no_files | ⚪ no_files | **fails in Israel too** (not geo-blocking) |
| STOP_MARKET | ⚠️ error (LISTING_FAILED StopMarket (temporary:unknown): error_perm: 530 Not logged in. Username/password incorrect, user disabled, or user logged in too many times. The next scrape lists again.) | ⚠️ error (LISTING_FAILED StopMarket (temporary:unknown): error_perm: 530 Not logged in. Username/password incorrect, user disabled, or user logged in too many times. The next scrape lists again.) | **fails in Israel too** (not geo-blocking) |
| SUPER_YUDA | ⚠️ error (LISTING_FAILED SuperYuda (temporary:unknown): error_perm: 530 Not logged in. Username/password incorrect, user disabled, or user logged in too many times. The next scrape lists again.) | ⚠️ error (LISTING_FAILED SuperYuda (temporary:unknown): error_perm: 530 Not logged in. Username/password incorrect, user disabled, or user logged in too many times. The next scrape lists again.) | **fails in Israel too** (not geo-blocking) |
| YELLOW | ⚠️ error (LISTING_FAILED Yellow (temporary:unknown): error_perm: 530 Not logged in. Username/password incorrect, user disabled, or user logged in too many times. The next scrape lists again.) | ⚠️ error (LISTING_FAILED Yellow (temporary:unknown): error_perm: 530 Not logged in. Username/password incorrect, user disabled, or user logged in too many times. The next scrape lists again.) | **fails in Israel too** (not geo-blocking) |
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
| RAMI_LEVY | ✅ reachable | ✅ reachable | works everywhere |
| SALACH_DABACH | ✅ reachable | ✅ reachable | works everywhere |
| SHEFA_BARCART_ASHEM | ✅ reachable | ✅ reachable | works everywhere |
| SHUFERSAL | ✅ reachable | ✅ reachable | works everywhere |
| SHUK_AHIR | ✅ reachable | ✅ reachable | works everywhere |
| SUPER_SAPIR | ✅ reachable | ✅ reachable | works everywhere |
| TIV_TAAM | ✅ reachable | ✅ reachable | works everywhere |
| WOLT | ✅ reachable | ✅ reachable | works everywhere |
| YOHANANOF | ✅ reachable | ✅ reachable | works everywhere |
| ZOL_VEBEGADOL | ✅ reachable | ✅ reachable | works everywhere |
