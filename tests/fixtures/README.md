Shaped like Apple's answers and trimmed; the apps in the search are made up:

- `itunes-search-sourdough-it.json`: iTunes Search for "sourdough" in Italy, 2026-10-22, only the fields
  `appstore.summary` keeps. Acme (9876543210) is at 140.
- `itunes-lookup-page-it.json`: iTunes Lookup for two made-up apps in Italy, with the fields `appstore.page` reads:
  Acme with three iPhone screenshots and one iPad, Basil with no ratings and no screenshots. Image addresses are shaped
  like Apple's (`…/<file>/<width>x<height>bb.jpg`).
- `appstore-page-it.html`: a product page of apps.apple.com reduced to its data script, for the made-up Acme in Italy:
  subtitle, two in-app purchases, three similar apps (one without an ID). Shaped after pages read on 2026-12-08.
- `ads-popularity.json`: Apple Ads `POST /v1/insights/apps/search-term-popularity/query`, week of
  2026-10-11, IT and US, terms cucina, sourdough, recipes, ricette veloci, slow cooking (only two listed).
- `ads-campaigns.json`: Apple Ads Platform API answers per endpoint (keyword and target CPA suggestions, campaigns,
  campaign, keyword and search term reports, impression share) for Acme in Italy, written after the response models
  in Apple's documentation (developer.apple.com/documentation/apple-ads-platform-api), not captured from an account.
