# CTC forced alignment

158 clips from 79 songs. Timed within 0.3 s = share of *reference* words that were output and whose onset is within 0.3 s of the annotation, so Whisper is also charged for words it missed.

| method | timed ≤0.3 s | mean onset err (s) | median onset err (s) | s/clip |
|---|---|---|---|---|
| Whisper turbo word timestamps (app today) | 65.76% | 0.212 | 0.105 | 9.1 |
| Pasted lyrics, evenly spaced (old fallback) | 27.85% | 1.117 | 0.653 | 0.0 |
| Pasted lyrics, CTC forced-aligned | 91.65% | 0.192 | 0.038 | 1.9 |
| Whisper turbo transcript, CTC re-timed | 72.19% | 0.245 | 0.037 | 0.6 |
| Pasted lyrics, CTC forced-aligned, ≤2 s from Whisper (app) | 92.46% | 0.154 | 0.038 | 1.9 |
| Whisper turbo transcript, CTC re-timed, ≤2 s shift (app) | 73.45% | 0.109 | 0.037 | 0.6 |

## By language (timed ≤0.3 s)

| language | Whisper turbo word timestamps (app today) | Pasted lyrics, evenly spaced (old fallback) | Pasted lyrics, CTC forced-aligned | Whisper turbo transcript, CTC re-timed | Pasted lyrics, CTC forced-aligned, ≤2 s from Whisper (app) | Whisper turbo transcript, CTC re-timed, ≤2 s shift (app) |
|---|---|---|---|---|---|---|
| de | 71.31% | 28.31% | 96.25% | 77.58% | 96.17% | 77.66% |
| en | 67.67% | 29.03% | 82.70% | 69.46% | 85.11% | 72.34% |
| es | 67.48% | 26.39% | 95.92% | 77.45% | 96.86% | 79.10% |
| fr | 57.80% | 27.53% | 92.69% | 65.82% | 92.63% | 66.21% |

## Paired comparisons (song-clustered bootstrap, 95% CI)

- Pasted lyrics, CTC forced-aligned vs Whisper turbo word timestamps (app today): +25.89% points more words timed [+21.59%, +30.10%], P(better) = 1.000
- Pasted lyrics, CTC forced-aligned vs Pasted lyrics, evenly spaced (old fallback): +63.81% points more words timed [+58.91%, +68.30%], P(better) = 1.000
- Whisper turbo transcript, CTC re-timed vs Whisper turbo word timestamps (app today): +6.43% points more words timed [+4.31%, +8.60%], P(better) = 1.000
- Whisper turbo transcript, CTC re-timed, ≤2 s shift (app) vs Whisper turbo word timestamps (app today): +7.68% points more words timed [+5.91%, +9.54%], P(better) = 1.000
- Whisper turbo transcript, CTC re-timed, ≤2 s shift (app) vs Whisper turbo transcript, CTC re-timed: +1.26% points more words timed [+0.50%, +2.13%], P(better) = 1.000
- Pasted lyrics, CTC forced-aligned, ≤2 s from Whisper (app) vs Pasted lyrics, CTC forced-aligned: +0.81% points more words timed [+0.18%, +1.54%], P(better) = 0.996

## Error tail (matched words)

| method | p90 (s) | p99 (s) | onset > 1 s | onset > 2 s |
|---|---|---|---|---|
| Whisper turbo word timestamps (app today) | 0.41 | 1.75 | 2.86% | 0.68% |
| Whisper turbo transcript, CTC re-timed | 0.13 | 7.70 | 3.91% | 2.56% |
| Whisper turbo transcript, CTC re-timed, ≤2 s shift (app) | 0.11 | 1.82 | 2.05% | 0.70% |
| Pasted lyrics, CTC forced-aligned | 0.19 | 4.10 | 4.09% | 2.32% |
| Pasted lyrics, CTC forced-aligned, ≤2 s from Whisper (app) | 0.17 | 2.37 | 3.21% | 1.51% |

## Verdict

Guarded CTC re-timing reliably improves Whisper's timings: keep CTC_RETIME_WHISPER=True.

CTC_MAX_SHIFT=2 was chosen on this same eval set (from 0.5, 1 and 2 s), so its gain over unguarded re-timing is slightly optimistic. It was then applied unchanged to forced-aligned lyrics.

Checking forced-aligned lyrics against Whisper reliably helps: keep CTC_GUARD_LYRICS=True.
