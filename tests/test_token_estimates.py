"""estimate_tokens is calibrated against a real tokenizer, not four characters per token."""

import time

import pytest

from kunji.providers.base import estimate_tokens

# The real counts below were measured with OpenAI's cl100k_base encoding (tiktoken 0.14.0). Models
# differ: o200k_base (gpt-4o, o-series) is within a few percent of cl100k for English and code and
# lower for Hindi, and local servers use their own tokenizers. A single fallback estimate has to
# pick a middle ground, so these tests allow 15%.
ENGLISH = """\
The terminal is the best interface for a tool you use all day. It starts in a fraction of a
second, it works over ssh, and it composes with everything else you already run. That is the
idea behind kunji: one small program that talks to every model you have a key for, from the
powerful hosted models to the modest one running on your own laptop.

Most people who use more than one model do it for practical reasons. One model is good at
writing, another is better at code, and a third is cheap enough for the boring work. Switching
between them usually means switching between four different web pages, four subscription tabs
and four sets of limits. A terminal tool can remove that friction, because the model becomes an
argument rather than a destination.
"""

CODE = """\
def resolve_ref(ref: str, cfg: Config) -> tuple[ProviderSpec, str]:
    \"\"\"Split provider:model, falling back to the configured default model.\"\"\"
    ref = (ref or cfg.get_str("default_model")).strip()
    if ":" not in ref:
        raise ConfigError(f"Expected provider:model, got {ref!r}")
    provider_id, model = ref.split(":", 1)
    spec = BUILTIN.get(provider_id)
    if spec is None:
        raise ConfigError(f"Unknown provider {provider_id!r}")
    return spec, model or spec.default_model
"""

JSON_SAMPLE = """\
{
  "id": "chatcmpl-9x2Kq7",
  "object": "chat.completion",
  "model": "gpt-4o-mini",
  "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done."}}],
  "usage": {"prompt_tokens": 128, "completion_tokens": 64, "total_tokens": 192}
}
"""

HINDI = """\
अपने शब्दों में कहें तो टर्मिनल बहुत लोगों के लिए सबसे तेज़ जगह है। यह तुरंत खुलता है, किसी सर्वर पर भी
चलता है और दूसरे कमांड के साथ मिलकर काम करता है। इसीलिए कुंजी एक छोटा सा प्रोग्राम है जो आपकी सभी
मॉडलों से बात करता है। आपकी चाबियाँ आपके कंप्यूटर की कीचेन में रहती हैं, किसी फ़ाइल में नहीं।
हर अनुरोध सीधे आपके मशीन से उस सेवा तक जाता है, बीच में कोई और नहीं होता। खर्च का हिसाब भी आपकी
मशीन पर ही रहता है, इसलिए आप देख सकते हैं कि हर जवाब का कितना खर्च हुआ और उसे कभी भी मिटा सकते हैं।
"""

CJK = """\
终端是最好的工具界面。它启动很快，可以通过 ssh 使用，也能和其他命令组合。这就是 kunji 的想法：
一个小程序，连接你有密钥的每一个模型，从云端的大模型到自己笔记本上的小模型。重要的是什么留在本地。
你的密钥放在系统钥匙串里，不会写进会被提交到仓库的配置文件。每个请求都从你的机器直接发到你选择的
提供商，没有中间人。用量的记录也保存在你自己的磁盘上，所以你能看到每个回答花了多少钱，也可以随时删除。
"""

ENGLISH_TOKENS = 163
CODE_TOKENS = 123
JSON_TOKENS = 90
HINDI_TOKENS = 480
CJK_TOKENS = 199


def _old_estimate(text: str) -> int:
    """What estimate_tokens returned before it was calibrated."""
    return max(1, len(text) // 4) if text else 0


@pytest.mark.parametrize(
    ("name", "sample", "real"),
    [
        ("english", ENGLISH, ENGLISH_TOKENS),
        ("code", CODE, CODE_TOKENS),
        ("json", JSON_SAMPLE, JSON_TOKENS),
        ("hindi", HINDI, HINDI_TOKENS),
        ("cjk", CJK, CJK_TOKENS),
    ],
)
def test_matches_a_real_tokenizer(name, sample, real):
    estimate = estimate_tokens(sample)
    error = abs(estimate - real) / real
    assert error <= 0.15, f"{name}: estimated {estimate} tokens, real {real} ({error:.0%} off)"


@pytest.mark.parametrize(
    ("name", "sample", "real"),
    [
        ("json", JSON_SAMPLE, JSON_TOKENS),
        ("hindi", HINDI, HINDI_TOKENS),
        ("cjk", CJK, CJK_TOKENS),
    ],
)
def test_beats_the_old_four_characters_per_token_estimate(name, sample, real):
    new = abs(estimate_tokens(sample) - real)
    old = abs(_old_estimate(sample) - real)
    assert new < old, f"{name}: old was {old} tokens off, new is {new}"


def test_worst_case_error_is_far_lower_than_the_old_estimate():
    # The flat four characters per token was a decent average for English and code, and badly
    # wrong for everything else. The calibrated estimate gives that up for a much lower worst case.
    samples = [
        (ENGLISH, ENGLISH_TOKENS),
        (CODE, CODE_TOKENS),
        (JSON_SAMPLE, JSON_TOKENS),
        (HINDI, HINDI_TOKENS),
        (CJK, CJK_TOKENS),
    ]
    new_worst = max(abs(estimate_tokens(text) - real) / real for text, real in samples)
    old_worst = max(abs(_old_estimate(text) - real) / real for text, real in samples)
    assert new_worst <= 0.15, f"worst case is {new_worst:.0%} off"
    assert old_worst > 0.5, f"the old estimate was only {old_worst:.0%} off, so this is not a win"


def test_english_prose_does_not_regress():
    # The old estimate was 16% high on this paragraph; the calibrated one stays inside that.
    new_error = abs(estimate_tokens(ENGLISH) - ENGLISH_TOKENS)
    assert new_error <= abs(_old_estimate(ENGLISH) - ENGLISH_TOKENS)


def test_empty_text_costs_nothing():
    assert estimate_tokens("") == 0


def test_whitespace_only_stays_tiny():
    assert estimate_tokens("   \n\t  ") == 1


def test_a_single_character_is_one_token():
    assert estimate_tokens("a") == 1
    assert estimate_tokens("।") == 1


def test_longer_text_never_estimates_fewer_tokens():
    text = ENGLISH + CODE + JSON_SAMPLE + HINDI + CJK
    previous = 0
    for end in range(0, len(text), 7):
        estimate = estimate_tokens(text[:end])
        assert estimate >= previous, f"estimate dropped at {end}: {estimate} < {previous}"
        previous = estimate


def test_non_latin_text_costs_more_per_character_than_english():
    assert estimate_tokens(HINDI) / len(HINDI) > 3 * estimate_tokens(ENGLISH) / len(ENGLISH)
    assert estimate_tokens(CJK) / len(CJK) > 3 * estimate_tokens(ENGLISH) / len(ENGLISH)


def test_a_large_message_is_estimated_quickly():
    big = (ENGLISH + CODE) * 40
    started = time.perf_counter()
    estimate_tokens(big)
    elapsed = time.perf_counter() - started
    assert len(big) > 20_000
    assert elapsed < 2.0, f"estimating {len(big)} characters took {elapsed:.2f}s"
