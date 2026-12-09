# Model relaunch proposal

The production chat system uses hosted DeepSeek and GLM. No local trainable weights for that deployed endpoint are present. The earlier Gemma adapter configuration points at a different model. For a reproducible independent candidate, use the publicly licensed Qwen base weights below. These are proposals for an original assistant with licensed data, not recreations of the existing game characters or voices.

## Trainable parts

The counts below come from the safetensors headers of the specific public revisions, without loading weights.

| Candidate | Adaptation | Trainable | Frozen |
|---|---|---:|---|
| [Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B), `1cfa9a7208912126459214e8b04321603b3df60c` | 36 layers, self-attention q/k/v/o projections, LoRA r16 | 11.8M (0.293%) | embeddings, MLP, normalization, output |
| [Qwen3-TTS 1.7B Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base), `fd4b254389122332181a7c3db7f27e918eec64e3` | 28 talker layers, self-attention q/k/v/o projections, LoRA r16 | 6.4M (0.306%, including tokenizer in denominator) | text embeddings, code predictor, speaker encoder, speech tokenizer |

Both repositories report Apache-2.0 in their metadata. Weight storage is about 8 GB and 4.5 GB respectively; adapter optimizer estimates are about 190 MB and 103 MB before activations. Select hardware only after measuring batch memory. The currently deployed voice weights are quantized inference artifacts, so training should begin from the unquantized base.

## Data and evaluation

- Chat: write original examples independently of Discord API message content. Target 1,000–2,000 reviewed training examples, with an independently authored validation holdout of at least 100, covering short Korean conversation, follow-ups, tool selection, missing evidence, interruption, and appropriate refusal. Preserve a prompt-driven base as the baseline. Measure correctness and preference separately from latency.
- Voice: obtain explicit permission covering model training and service distribution for the speaker. Compare zero-shot speech with an adapter trained on 30–60 minutes of clean permitted recordings when available. Hold out entire utterances and speakers as appropriate; score pronunciation, intelligibility, first audio latency, and real-time factor. Do not use the existing game voice corpus without separate rights.
- Deployment: only promote an adapter if it beats the base on its holdout and does not regress its repeated-use tests. Keep the baseline as a fallback. The daily `usage_metrics` counters provide deployed latency and failure measurement without storing user message content.

## Initial baseline

The eight synthetic prompts in `finetune/relaunch/eval_cases.json` are a smoke check, not a validated preference benchmark. The existing hosted models pass the basic checks; the evaluator excludes tool and Discord delivery latency.

## Payment release

Payments remain closed by default. Sandbox tests use a separate database and test credentials. New purchase initiation requires `CREDIT_TOPUP_ENABLED=1` and live credentials in production. The only launch packages are 1,000 and 5,000 KRW. The shared-wallet betting endpoint is retired; no paid currency is usable for betting. Recheck applicable IP, voice, payment provider and refund terms before opening checkout. Confirm and refund against the provider's sandbox first; do not change production credentials during development.
