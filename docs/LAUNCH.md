# Going live

## 1. Buy the name
`hindipdftoword.com` and `hindipdftoword.in` looked unregistered on 27 December 2026. Check again before paying, and search for existing trademarks. To use another name, set `SITE_NAME`.

## Live now (28 December 2026)
https://hindi-pdf-to-word.vercel.app, on Vercel's free plan. Publish again with `vercel deploy --prod` from the project folder.

- Files up to 4 MB (Vercel refuses more than 4.5 MB), 1 CPU, about 20 to 30 seconds per scanned page. Reading stops after 45 seconds, about 2 scanned pages, because some mobile networks lose answers that take longer. The rest stay pictures, with a note. A bigger server removes this limit.
- The free plan has a monthly allowance of computing time and pauses the site when it is used up. Check its rules on commercial use before charging money.
- Settings there: `SITE_URL`, `SECRET_KEY`, `PROXY_HOPS=1`, `MAX_MB=4`, `WORKERS=1`, `OCR_THREADS=1`, `CONVERT_SECONDS=230`, `OCR_BUDGET=45`. Queue (45 s) plus conversion must stay under Vercel's 300 seconds.

## 2. Host it
It runs on Vercel from the Dockerfile (project `hindi-pdf-to-word`). `vercel deploy` makes a preview, `vercel deploy --prod` replaces the public site.

Settings there: `SITE_URL`, `SECRET_KEY`, `PROXY_HOPS=1`, `MAX_MB=4` (Vercel refuses uploads over 4.5 MB), `PORT`.

Vercel's free Hobby plan is for non-commercial use. Move to a paid plan or another host before charging anyone. Any host that runs a Dockerfile works: 1 to 2 CPUs and 2 GB of memory. On a host without the upload limit, set `MAX_MB=15`.

The daily count travels in a signed cookie, so it holds when the host runs several copies. The cap per network is kept by each copy on its own.

| Setting | Meaning |
|---|---|
| `SITE_URL` | Public address. With `https://` it turns on indexing and secure cookies |
| `SECRET_KEY` | Random, 16+ characters. Required when live |
| `PROXY_HOPS` | Trusted proxies in front of the app. If this is wrong, all visitors share one daily limit |
| `FREE_PER_DAY`, `FREE_PER_NETWORK` | 3 and 30 |
| `OCR_PAGES`, `MAX_PAGES`, `MAX_MB`, `WORKERS` | 10, 50, 15, 2 |
| `GOOGLE_VERIFY` | Code from Google Search Console |

After deploying, use up 3 PDFs on your phone's mobile data, then check that a computer on Wi-Fi still shows 3 left.

## 3. Get found
Nobody can promise first place on Google. The name should rank soonest. Then aim for searches the big sites do not answer: "kruti dev pdf to word", "hindi pdf copy paste problem", "krutidev pdf to unicode". "PDF to Word" alone is out of reach for a new site.

Built in: a separate page for each need in English and Hindi, language links, sitemap, FAQ data, share image, fast pages without trackers.

Do these in order:
1. Add the site to Google Search Console and Bing Webmaster Tools, and submit `/sitemap.xml`.
2. After two weeks, read which searches show the site, and write a page only for a real need you see there.
3. Get honest links: a GitHub write-up of the accuracy test, and useful answers where people ask about this problem. Do not buy links.
4. Ask 10 typists, clerks or coaching centres to try it. Whether they come back matters more than ranking.

## 4. Charge for it
Built, and off until these are set. Payment is direct UPI, with no gateway and no fee, so the owner confirms each one on `/owner`.

| Setting | Meaning |
|---|---|
| `UPI_ID`, `UPI_NAME` | Where the money goes. Shown to buyers. Without them nothing is sold |
| `OWNER_KEY` | Random, 20+ characters. Opens `/owner` |
| `PAY_CONTACT` | E-mail for questions and refunds. Shown to buyers |
| `PASS_PRICE`, `PASS_DAYS`, `PASS_PER_DAY` | 49, 30, 50 |

A new pass works for one day. "Money received" extends it to the full time, "Not received" ends it.
Vercel's free plan does not allow taking payments: move the site before switching this on.
