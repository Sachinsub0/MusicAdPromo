# Whisper decoding grid

158 clips from 79 songs; 27 of 27 configurations complete.

| rank | setting | decode_id | corpus WER | CER | timed ≤0.3 s | onset err (s) | s/clip |
|---|---|---|---|---|---|---|---|
| 1 | large-v3-turbo/mix beam=5 temp=fallback vad=off lang_hint=False | 596ad98060 | 26.36% | 16.68% | 65.76% | 0.212 | 9.1 |
| 2 | large-v3-turbo/mix beam=5 temp=fallback vad=off lang_hint=True | dde45083a7 | 27.02% | 16.61% | 65.03% | 0.210 | 5.0 |
| 3 | small/mix beam=5 temp=fallback vad=off lang_hint=True | dde45083a7 | 32.30% | 17.68% | 62.01% | 0.206 | 2.5 |
| 4 | small/mix production | 79b9a07fa1 | 32.60% | 17.94% | 61.63% | 0.212 | 3.5 |
| 5 | small/mix beam=5 temp=fallback vad=off lang_hint=False | 596ad98060 | 32.69% | 18.16% | 61.18% | 0.218 | 3.7 |
| 6 | small/mix beam=5 temp=greedy-T0 vad=off lang_hint=True | 725eaf9f45 | 33.12% | 19.20% | 60.84% | 0.238 | 2.2 |
| 7 | small/mix beam=5 temp=greedy-T0 vad=off lang_hint=False | b73bd2886c | 33.46% | 19.45% | 60.52% | 0.226 | 3.0 |
| 8 | small/mix beam=1 temp=fallback vad=off lang_hint=False | 678ab6360d | 34.40% | 18.75% | 60.36% | 0.233 | 3.0 |
| 9 | small/mix beam=1 temp=fallback vad=off lang_hint=True | 6f0aad05a2 | 34.54% | 18.97% | 60.43% | 0.193 | 1.8 |
| 10 | small/mix beam=1 temp=greedy-T0 vad=off lang_hint=True | a12198e5d9 | 34.56% | 18.48% | 60.59% | 0.209 | 1.5 |

## Best vs production (song-clustered paired bootstrap, 95% CI)

- WER reduction: 6.25% points [3.20%, 9.30%], P(best better) = 1.000, 79 songs
- Untimed-word reduction: 4.13% points [1.15%, 7.10%], P(best better) = 0.996
- Clips: best better on 106, worse on 31, tied on 21

## To ship the winner

Set in `shared/alignment_v7.py`:

```python
MODEL_SIZE='large-v3-turbo'
PRODUCTION_DECODE={'beam_size': 5, 'temperature': [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], 'vad_filter': False}
```
