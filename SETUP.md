# Setup on an iPad (Safari)

You need free accounts at github.com and supabase.com, and a Gmail account for sending.
Never paste secrets into chat or into a file in the repository.

## 1. GitHub
1. Create a **public** repository, e.g. `idx-screener`, and add these project files
   (or ask Claude to push them for you). Public keeps the web hosting and daily runs free.
   The code is visible to others; your keys and data are not in it.
2. Settings > Pages > Deploy from a branch > `main`, folder `/docs`. Note the web address shown.

## 2. Supabase
1. New project (region: Singapore).
2. SQL Editor > paste all of `supabase/schema.sql` > Run. **Copy the invite code it shows.**
3. Authentication > URL Configuration: set Site URL and Redirect URL to your web address.
4. Authentication > Emails > SMTP Settings: host `smtp.gmail.com`, port `465`, your Gmail,
   and a Google **App Password** (Google Account > Security; needs 2-Step Verification).
   Without this, sign-up emails will not reach invited people.
5. Project Settings > API Keys: note the Project URL, the **publishable** key and the **secret** key.

## 3. Keys
1. Open `<your web address>keys.html` and copy the three values somewhere private.
2. In GitHub, edit `docs/config.js`: Project URL, publishable key, VAPID public key.

## 4. Server function
1. Supabase > Edge Functions > Deploy a new function > Via Editor. Name it `api`,
   paste `supabase/functions/api/index.ts`, deploy.
2. In the function's settings, turn **Verify JWT** off (the function checks sign-in itself).
3. Edge Functions > Secrets, add:
   - `ENC_KEY`
   - `GH_REPO` as `yourname/idx-screener`
   - `GH_TOKEN`: GitHub > Settings > Developer settings > Fine-grained token,
     only this repository, permission **Actions: Read and write**

## 5. Daily scan
GitHub repository > Settings > Secrets and variables > Actions, add:
`SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `ENC_KEY`, `SMTP_USER` (Gmail), `SMTP_PASS` (App Password),
`VAPID_PRIVATE_KEY`.

## 6. First use
1. Open the web address, tap **I have an invite code**, register, confirm by email, sign in.
2. Add your Qanvo key and tap **Test**. This is the connection test: it should show IDX stocks
   and must not say "This is NOT the full list".
3. Share > Add to Home Screen. Open from the icon, then Settings > Turn on notifications.
4. Make a screener and tap **Run now**. Check a few results against your usual charting app.

## Good to know
- Scans run 17:17 Jakarta on weekdays, with a retry at 19:17. GitHub may start them late.
- Version 1: Indonesian stocks only for rule-based screeners.
- Arthara Investor plan has no whole-market download, so a full scan uses about 320 requests
  a day (about 7,000 a month, of 7,500 market requests). "Run now" uses the same amount,
  so use it sparingly. Its prices are not adjusted for stock splits.
- Yahoo is unofficial and for personal use. It can change or block at any time.
- If Qanvo's answer can't be read, the report says "not run" instead of "no matches".
