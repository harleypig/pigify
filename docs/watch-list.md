# Watch list

Items to **re-evaluate periodically** rather than act on now — typically a
decision deferred until something external changes (a deprecated API gets a
replacement, a frozen data source thaws). These are deliberately kept out of
`TODO.md`, which holds only **actionable** work. On the relevant trigger,
re-verify and update the dated **Re-evaluated** line in place.

## Spotify audit

The `/spotify-audit` run (2026-06-12) against `rules/spotify.md`. The
actionable findings shipped: playlist-modify scopes, 429/`Retry-After`
handling, the Feb-2026 `/items` + `/me/library` migrations, the `market`
decision (**ADR-0002**), and the verified `/me/tracks*` batch cap — see the
merged history.

**Re-run 2026-06-17:** no new findings. Auth (server-side Authorization
Code, secret server-side — PKCE not required for a confidential backend),
proactive token refresh, 429 handling, the `/me/library` writes/contains,
relinking (ADR-0002), batch caps, and the SDK prerequisites (`streaming`
scope, HTTPS, CSP/Permissions-Policy delegating autoplay + encrypted-media)
re-verified clean.

### Developer Terms and Developer Policy — read 2026-12-13

One read of Spotify's own pages, fetched with `curl` on 2026-12-13
(2026-12-14 01:01 UTC) and read as rendered text. Spotify can change them
at any time, so re-fetch before relying on a quote below. This records
what the text says and what it leaves unclear; it draws no legal
conclusion and recommends no product change.

- **Developer Terms**, <https://developer.spotify.com/terms>: *"Last
  Updated: December 8, 2026"*.
- **Developer Policy**, <https://developer.spotify.com/policy>:
  *"Effective as of 7 January, 2027"*. That date was in the future when
  the page was read, and the page shows no other version, so it does not
  say which text applies before 7 January 2027.

No earlier read recorded either document's date, so these are the first
dates on record here. The clauses below bear on what pigify does, each
quoted exactly, with the pigify behaviour it could touch
(`docs/INTEGRATIONS.md`, `.claude/CONVENTIONS.md` *Compliance — caching &
attribution*).

1. **Policy, III. Some prohibited applications:** *"Do not create any
   product or service which is integrated with streams or any other
   content from another service, including but not limited to song
   lyrics."*
   - *pigify:* the track-detail panel shows, beside Spotify's track data,
     content fetched from Last.fm (playcount, listeners, tags, wiki
     summary, similar tracks), MusicBrainz (recording metadata, tags) and
     Wikipedia (article summary and thumbnail).
   - *Says:* song lyrics are one example of the content meant.
   - *Unclear:* the page does not define "integrated with" or "content
     from another service", or say whether metadata and encyclopedia text
     shown next to Spotify content fall within them.
2. **Policy, III:** *"Do not build an SDA that enables the transfer of
   data to another service, except for the purpose of enabling a user to
   transfer their personal data, or the metadata of the user's own
   playlists to another service."*
   - *pigify:* Last.fm scrobbling and now-playing send the track a user
     plays; favorites sync writes Spotify Saved Tracks to Last.fm loved
     tracks; enrichment lookups send a track's title, artist and ISRC to
     Last.fm, MusicBrainz and Wikipedia.
   - *Says:* a user's own personal data and own playlists' metadata are
     excepted.
   - *Unclear:* whether listening history and saved tracks are "their
     personal data" in this sense, and whether a lookup query is a
     "transfer of data".
3. **Terms, IV. Restrictions, Transfer to third parties:** *"Except as
   otherwise set out in these Developer Terms, do not transfer Spotify
   Content to third parties, including directly or indirectly transferring
   any data (including aggregate, anonymous or derivative data) received
   from Spotify to, or use such data in connection with, any ad network,
   ad exchange, data broker, or other advertising or monetization-related
   toolset, even if a user consents to such transfer or use."*
   - *pigify:* the same flows as clause 2.
   - *Unclear:* whether the opening prohibition stands on its own or is
     bounded by the advertising list that follows it.
4. **Policy, III:** *"Do not analyze the Spotify Content or the Spotify
   Service for any purpose, including without limitation, creating new or
   derived listenership metrics, benchmarking, functionality, usage
   statistics, user metrics, or building profiles of users, including for
   the purpose of targeting them with advertising or marketing."*
   - *pigify:* keeps per-user play and skip counts keyed by Spotify track
     id (`TrackStat`), and sorts and filters a user's tracks by them.
   - *Unclear:* whether counts shown back only to the user they describe
     are "derived listenership metrics" or "usage statistics".
5. **Policy, III:** *"Do not build products or services that mimic, or
   replicate or attempt to replace a core user experience of Spotify or
   its group companies without our prior written permission. Your product
   or service must add independent value or functionality that improves
   users’ interactions with Spotify."*
   - *pigify:* a custom Spotify frontend with playback through the Web
     Playback SDK, playlist management and a now-playing bar, alongside
     recipes, favorites sync, scrobbling and enrichment.
   - *Unclear:* what counts as "a core user experience", and how much
     added function is "independent value".
6. **Policy, VI. Naming and Branding, Visual Differentiation:** *"Your
   SDA must be visually distinguishable from the Spotify Service. You must
   not adopt an overall look-and-feel, color scheme, typography, layout,
   or interface design that would cause a reasonable user to believe the
   SDA is a Spotify product or service. Without limiting the generality
   of the foregoing, you must not use Spotify Mix, Spotify Circular, or
   any other proprietary Spotify typeface in your SDA."*
   - *pigify:* its own themes (`docs/THEMING.md`), and the Bricolage
     Grotesque and Space Mono fonts (`frontend/package.json`).
   - *Says:* the named typefaces are out.
   - *Unclear:* the rest is judged against "a reasonable user", and the
     page gives no further test.
7. **Terms, IV, Storing Spotify Content:** *"Except as otherwise set out
   in these Developer Terms, you may not create persistent copies of,
   store, aggregate or create compilations or databases of Spotify
   Content."* Local caching is *"limited to the temporary caching of:
   metadata and cover art"* (or Premium-only conditional downloads).
   - *pigify:* stores no catalogue copy; keeps Spotify track ids with its
     own counts, a transient scrobble queue holding artist, track and
     album names, and a TTL-bounded enrichment cache keyed by artist and
     title or by ISRC.
   - *Unclear:* the Terms define Spotify Content as *"any content, data,
     information or material made available through or obtained by using
     the Spotify Platform"*, which does not say whether an identifier
     kept as a key falls within it.
8. **Terms, IV, AI-Assisted Development Tools:** *"you are strictly
   prohibited from inputting, or directing the AI-Assisted Development
   Tool to input, any other Spotify Content into any AI-Assisted
   Development Tool for any purpose."* This bears on how pigify is
   developed rather than on what it does.
   - *pigify:* some changes are written with such tools (commits carry an
     AI co-author trailer).
   - *Unclear:* whether test fixtures or sample API responses kept in the
     repository count as "Spotify Content" handed to such a tool.

**Open question for the owner:** do clauses 1 to 8, as they read on
2026-12-13, reach pigify's enrichment, its Last.fm writes, its play counts
or how it is developed, and is that to be put to Spotify, taken to
counsel, or recorded as an accepted risk?

### Deprecated endpoints — re-evaluate each `/spotify-audit` run

These depend on **deprecated Spotify endpoints with no drop-in replacement**.
Don't re-flag them statically — on **each `/spotify-audit` run, re-verify
against current docs (Context7)** whether Spotify shipped a replacement or
un-deprecated them, or an open alternative's status changed; then update the
**Re-evaluated** line. The drop-vs-keep product call can wait on that.

- **Deprecated `/audio-analysis` (now-playing waveform).** `spotify.py`
  `get_audio_analysis` → the waveform (`player.py`); already degrades to an
  empty waveform. *No open replacement:* needs per-track time-series
  loudness/segments — AcousticBrainz's data isn't time-series, and Essentia
  needs raw audio Spotify won't give. Likely a drop.
  **Re-evaluated 2026-06-17:** still no replacement (reference page persists
  for grandfathered apps; no new endpoint, 404 for new apps).
- **Deprecated `/audio-features` (sort-by-feature + recipe filters).**
  `spotify.py` `get_audio_features` → `recipes.py`, `playlists.py` /
  `sort_fields.py`. *Candidate open replacement:* **AcousticBrainz** (frozen
  July-2022 dump, keyed by MBID) carries BPM/key/danceability/mood
  descriptors, and pigify already resolves track → MBID via MusicBrainz, so
  the fields could be repopulated by MBID lookup (coverage frozen mid-2022;
  recent releases missing). MusicBrainz itself is metadata-only.
  **Re-evaluated 2026-06-17:** still frozen; ListenBrainz building a
  replacement, nothing drop-in yet.
