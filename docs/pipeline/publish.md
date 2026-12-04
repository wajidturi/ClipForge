# Publishing to YouTube (Phase 9b)

A planned post goes to YouTube only after **Confirm send** for that post. The
upload uses the user's own Google API client, so the quota, the tokens and the
videos stay theirs.

## Setup (once, about 5 minutes)

1. **Google Cloud project:** create one in the Google Cloud console.
2. **API:** in **APIs & Services › Library**, enable **YouTube Data API v3**, and **YouTube Analytics API** for watch time in Insights.
3. **Consent screen:** in **Google Auth Platform**, choose **External** and enter the app name and your email.
4. **Publish the app:** under **Audience**, press **Publish app** (In production).
   - While the app is in *Testing*, Google ends the connection after 7 days.
   - Google warns that the app is unverified. That's expected for your own app: choose **Advanced › Go to …** when you connect.
5. **Client:** under **Clients**, create one of type **Desktop app**.
   - A *Web application* client also works if the redirect URI shown in Settings is added to it. This is the one to use in server mode.
6. **Connect:** in **Settings › YouTube**, paste the client ID and secret, press **Save client**, then **Connect YouTube**.

### Limits Google sets

- **Videos stay private until an audit:** until Google audits the API project (the *YouTube API Services* audit form), YouTube keeps videos uploaded through it private. Make them public in YouTube Studio, or apply for the audit.
- **Daily quota:** 10,000 units a day, and an upload costs 1,600, so about 6 uploads a day. It resets at midnight Pacific time.

## Connection

| Step | What happens |
|---|---|
| Save client | `PUT /integrations/youtube/client`. The ID goes in `integrations.config`; the secret is encrypted in `integrations.secret_enc`. A new client ID clears the old tokens. |
| Connect | `POST /integrations/youtube/connect` returns Google's consent URL with PKCE (S256), `access_type=offline` and `prompt=consent`. The state and verifier are kept in memory for 10 minutes. |
| Callback | `GET /integrations/youtube/callback` exchanges the code, checks the upload scope, reads the channel (`channels?mine=true`), stores the refresh token and goes back to `/settings#youtube`. |
| Test | Refreshes the access token when needed and reads the channel again. An error is kept on the row and shown in Settings. |
| Disconnect | Revokes the refresh token at Google and forgets the tokens. The client stays. |

- **Scopes:** `youtube.upload`, `youtube.readonly` (the channel name and counts) and `yt-analytics.readonly` (watch time in Insights). The granted scopes are kept in the integration's config.
- **Secrets** (`core/secrets.py`):
  - They are encrypted with Fernet.
  - The key is derived from `CUTIFY_SECRET_KEY` when that is set (server mode). Otherwise it is `data/secret.key`, which is made on first use with owner-only permissions.
  - Losing the key only means connecting again.

## Sending a post

1. **Preview:** `GET /schedule/{id}/send` shows the channel, title, description, tags, when the video goes public and its size.
   - It also lists the **problems** that block sending:
     - not connected
     - not YouTube
     - the Short changed and needs approving again
     - no rendered video
     - already sent
   - Nothing is sent by this step.
2. **Confirm:** `POST /schedule/{id}/send {"confirm": true}` marks the post `approved` (confirmed) and queues one `schedule.publish` job.
   - Without `confirm: true` the request is refused.
   - While the post is being sent, it can't be moved or removed.
3. **Upload:** the job uploads the Short's current MP4 with the YouTube resumable protocol, in 8 MiB chunks, and reports progress.
   - **Metadata:** the title (at most 100 characters, `<` and `>` removed) and the post's caption as the description.
   - **Tags:** the hashtags and highlighted words, without `#`, deduplicated, and at most 500 characters in total.
   - **Category:** Gaming (20). Not made for kids.
   - **When it goes public:** a time more than 2 minutes ahead goes out as `private` with `publishAt`, and YouTube publishes it then, even when Cutify is closed. Otherwise the video is public right away.
4. **Result:**
   - **Sent:** the post becomes `sent` with the video ID and its `youtube.com/shorts/…` link. A Short whose last open post went out becomes `published`.
   - **Failed:** the post becomes `failed` with Google's reason in plain words (quota, upload limit, revoked access, …). It can be sent again or removed, and the Short stays `scheduled`.
   - **No automatic retry:** the job is never retried by itself, because a retried upload could post the video twice.

## Posting by hand (Post helper)

TikTok, Instagram, Facebook and X have no free API that Cutify can use: posting through a paid posting service was ruled out, and X charges per API post. A planned post for one of these platforms gets **Post it…** instead of Send.

1. **Download the video:** `GET /schedule/{id}/video` returns the Short's current MP4, named after its title.
2. **Copy the caption:** copies the post's caption to the clipboard.
3. **Open the platform:** opens its upload page (TikTok Studio upload, Instagram, Facebook Reels create, X compose).
4. **I posted it:** `POST /schedule/{id}/posted {"url": optional}` marks the post `sent`, with its link when given. The link must start with `http(s)://`.
   - The post then shows up in Insights, where its numbers can be typed in.
   - A Short whose last open post went out becomes `published`, as with YouTube.

## Not covered

- Posting to TikTok, Instagram, Facebook and X automatically (see the Post helper above).
- Several YouTube channels at once.

## Tests

- **`test_publish.py`:** Google is faked with `httpx.MockTransport`. The tests cover:
  - Secrets: encryption, and a changed key that can't read old blobs.
  - Connection: connect with PKCE, plus refused states, Test and Disconnect (with the token revoked).
  - Metadata: tags, `publishAt` or public now.
  - Sending:
    - The preview lists the problems.
    - Nothing goes out without a confirm.
    - A two-chunk resumable upload succeeds, and the post is `sent` and the Short `published`.
    - A quota failure can be sent again.
    - Only YouTube can be sent.
    - A Short that changed can't be sent until it is approved again.
