import pytest

from mathbank.ai_providers import (
    apply_model_thinking_policy,
    apply_bailian_thinking_policy,
    build_chat_completions_url,
    inject_reasoning_effort,
    parse_model_and_effort,
    resolve_draw_provider,
    resolve_ocr_fallbacks,
    resolve_ocr_provider,
    resolve_text_provider,
)


@pytest.mark.parametrize(
    ("configured", "expected_model", "expected_effort"),
    [
        ("gpt-5.6-sol:high", "gpt-5.6-sol", "high"),
        ("gpt-5.6-sol(XHigh)", "gpt-5.6-sol", "xhigh"),
        (
            "ZHONGZHAN_GPT/gpt-5.6-sol:max",
            "ZHONGZHAN_GPT/gpt-5.6-sol",
            "max",
        ),
        ("  gpt-5.6-sol : LOW  ", "gpt-5.6-sol", "low"),
        ("gpt-5.6-sol(default)", "gpt-5.6-sol", "default"),
        ("deepseek-chat", "deepseek-chat", None),
        ("model:unsupported", "model:unsupported", None),
        ("", "", None),
        (None, "", None),
    ],
)
def test_parse_model_and_effort(configured, expected_model, expected_effort):
    assert parse_model_and_effort(configured) == (expected_model, expected_effort)


@pytest.mark.parametrize(
    ("configured", "provider_code", "key_env", "expected_base"),
    [
        (
            "SILICONFLOW/deepseek-ai/DeepSeek-V3",
            "siliconflow",
            "SILICONFLOW_API_KEY",
            "https://api.siliconflow.cn/v1",
        ),
        (
            "BAILIAN/qwen-max",
            "bailian",
            "ALI_BAILIAN_API_KEY",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        ),
        (
            "DEEPSEEK/deepseek-chat",
            "deepseek",
            "DEEPSEEK_API_KEY",
            "https://api.deepseek.com",
        ),
        (
            "ZHONGZHAN_GPT/gpt-5.6-sol",
            "zhongzhan_gpt",
            "ZHONGZHAN_GPT_API_KEY",
            "https://api.openai.com/v1",
        ),
        (
            "ZHONGZHAN_CLAUDE/claude-sonnet",
            "zhongzhan_claude",
            "ZHONGZHAN_CLAUDE_API_KEY",
            "https://api.openai.com/v1",
        ),
        (
            "ATLASCLOUD/deepseek-ai/deepseek-v4.1-flash",
            "atlascloud",
            "ATLASCLOUD_API_KEY",
            "https://api.atlascloud.ai/v1",
        ),
    ],
)
def test_explicit_text_providers_resolve_to_expected_defaults(
    configured, provider_code, key_env, expected_base
):
    config = resolve_text_provider(configured, {key_env: "secret-value"})

    assert config.provider_code == provider_code
    assert config.api_key == "secret-value"
    assert config.api_base == expected_base
    assert config.chat_completions_url == f"{expected_base}/chat/completions"
    assert key_env in config.credential_label
    assert "secret-value" not in repr(config)


def test_unprefixed_models_keep_provider_selection_without_rewriting_model_id():
    environment = {
        "ALI_BAILIAN_API_KEY": "bailian-key",
        "DEEPSEEK_API_KEY": "deepseek-key",
    }

    qwen = resolve_text_provider("qwen3.7-max", environment)
    deepseek = resolve_text_provider("deepseek-v4-flash", environment)

    assert (qwen.provider_code, qwen.model_name, qwen.api_key) == (
        "bailian",
        "qwen3.7-max",
        "bailian-key",
    )
    assert (deepseek.provider_code, deepseek.model_name, deepseek.api_key) == (
        "deepseek",
        "deepseek-flash",
        "deepseek-key",
    )


def test_custom_base_and_reasoning_effort_are_resolved_together():
    config = resolve_text_provider(
        "ZHONGZHAN_GPT/gpt-5.6-sol:high",
        {
            "ZHONGZHAN_GPT_API_KEY": "transit-key",
            "ZHONGZHAN_GPT_BASE_URL": "https://transit.example/v1/",
        },
    )

    assert config.model_name == "gpt-5.6-sol"
    assert config.reasoning_effort == "high"
    assert config.chat_completions_url == "https://transit.example/v1/chat/completions"


@pytest.mark.parametrize(
    ("api_base", "expected"),
    [
        (None, None),
        ("", None),
        ("  ", None),
        ("https://transit.example/v1", "https://transit.example/v1/chat/completions"),
        ("https://transit.example/v1/", "https://transit.example/v1/chat/completions"),
        (
            "https://transit.example/v1/chat/completions",
            "https://transit.example/v1/chat/completions",
        ),
        (
            " https://transit.example/v1/chat/completions/ ",
            "https://transit.example/v1/chat/completions",
        ),
    ],
)
def test_chat_completions_url_is_normalized_once(api_base, expected):
    assert build_chat_completions_url(api_base) == expected


def test_text_provider_does_not_duplicate_complete_chat_endpoint():
    config = resolve_text_provider(
        "ZHONGZHAN_GPT/gpt-5.6-sol",
        {
            "ZHONGZHAN_GPT_API_KEY": "transit-key",
            "ZHONGZHAN_GPT_BASE_URL": (
                "https://transit.example/v1/chat/completions/"
            ),
        },
    )

    assert config.chat_completions_url == (
        "https://transit.example/v1/chat/completions"
    )


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
def test_reasoning_effort_is_allowlisted_normalized_and_pure(effort):
    original = {"model": "gpt-5.6-sol", "messages": [], "temperature": 0.2}

    result = inject_reasoning_effort(original, effort.upper())

    assert result == {
        **original,
        "reasoning_effort": effort,
    }
    assert result is not original
    assert "reasoning_effort" not in original
    assert "enable_thinking" not in original


@pytest.mark.parametrize("effort", [None, "", "default", "unsupported", "high\n"])
def test_default_or_invalid_reasoning_effort_leaves_payload_unchanged(effort):
    original = {
        "model": "gpt-5.6-sol",
        "enable_thinking": False,
        "provider_option": "keep-me",
    }

    result = inject_reasoning_effort(original, effort)

    assert result == original
    assert result is not original


@pytest.mark.parametrize(
    "provider_code",
    ["deepseek", "siliconflow", "zhongzhan_gpt", "zhongzhan_claude"],
)
def test_bailian_thinking_policy_is_a_pure_noop_for_other_providers(provider_code):
    original = {
        "model": "provider-model",
        "max_tokens": 777,
        "reasoning_effort": "high",
        "enable_thinking": True,
    }

    result = apply_bailian_thinking_policy(
        original,
        provider_code=provider_code,
        model_name="qwen3.8-max",
        task="solve",
        thinking_enabled=False,
    )

    assert result == original
    assert result is not original


def test_bailian_thinking_policy_preserves_legacy_custom_models():
    original = {"model": "qwen-vl-plus", "max_tokens": 2048}

    result = apply_bailian_thinking_policy(
        original,
        provider_code="bailian",
        model_name="qwen-vl-plus",
        task="ocr",
    )

    assert result == original


@pytest.mark.parametrize(
    ("enabled", "expected_limit"),
    [(True, 32768), (False, 16384)],
)
def test_qwen37_solve_uses_bounded_thinking_budget(enabled, expected_limit):
    result = apply_bailian_thinking_policy(
        {
            "model": "qwen3.7-plus",
            "max_tokens": 8192,
            "reasoning_effort": "high",
        },
        provider_code="bailian",
        model_name="qwen3.7-plus",
        task="solve",
        thinking_enabled=enabled,
    )

    assert result["enable_thinking"] is enabled
    assert result["max_completion_tokens"] == expected_limit
    assert "max_tokens" not in result
    assert "reasoning_effort" not in result
    if enabled:
        assert result["thinking_budget"] == 16384
    else:
        assert "thinking_budget" not in result


def test_qwen38_draw_uses_medium_effort_without_thinking_budget():
    result = apply_bailian_thinking_policy(
        {"model": "qwen3.8-max", "thinking_budget": 99999},
        provider_code="bailian",
        model_name="qwen3.8-max",
        task="draw",
    )

    assert result["enable_thinking"] is True
    assert result["reasoning_effort"] == "medium"
    assert result["max_completion_tokens"] == 32768
    assert "thinking_budget" not in result


@pytest.mark.parametrize(
    "task",
    ["classify", "parse", "paper_selection", "latex_diagnostic"],
)
def test_bailian_structured_tasks_disable_thinking_and_old_token_cap(task):
    result = apply_bailian_thinking_policy(
        {
            "model": "qwen3.7-flash",
            "max_tokens": 512,
            "reasoning_effort": "high",
        },
        provider_code="bailian",
        model_name="qwen3.7-flash",
        task=task,
    )

    assert result["enable_thinking"] is False
    assert "max_tokens" not in result
    assert "reasoning_effort" not in result
    assert "thinking_budget" not in result


def test_bailian_ocr_disables_thinking_with_bounded_completion():
    result = apply_bailian_thinking_policy(
        {"model": "qwen3.7-flash"},
        provider_code="bailian",
        model_name="qwen3.7-flash",
        task="ocr",
    )

    assert result["enable_thinking"] is False
    assert result["max_completion_tokens"] == 16384


def test_bailian_model_id_is_preserved_after_effort_is_removed():
    config = resolve_text_provider(
        "BAILIAN/qwen3.7-max:high",
        {"ALI_BAILIAN_API_KEY": "key"},
    )

    assert config.model_name == "qwen3.7-max"
    assert config.reasoning_effort == "high"


def test_bailian_ocr_defaults_to_current_flash_model():
    config = resolve_ocr_provider(
        "bailian",
        {"ALI_BAILIAN_API_KEY": "key"},
    )

    assert config.model_name == "qwen3.7-flash"


def test_draw_provider_removes_reasoning_suffix_and_keeps_legacy_transit_env():
    config = resolve_draw_provider(
        "ZHONGZHAN/gpt-5.6-luna:high",
        {
            "ZHONGZHAN_API_KEY": "legacy-key",
            "ZHONGZHAN_BASE_URL": "https://draw.example/v1",
        },
    )

    assert config.provider_code == "zhongzhan_gpt"
    assert config.model_name == "gpt-5.6-luna"
    assert config.reasoning_effort == "high"
    assert config.api_key == "legacy-key"
    assert config.chat_completions_url == "https://draw.example/v1/chat/completions"


def test_unknown_explicit_prefix_is_not_silently_rerouted():
    config = resolve_text_provider(
        "UNKNOWN/model-name",
        {"DEEPSEEK_API_KEY": "must-not-be-used"},
    )

    assert config.provider_code == "unknown"
    assert config.api_key is None
    assert config.api_base is None
    assert config.model_name == "model-name"


def test_ocr_provider_resolves_legacy_transit_settings_and_effort():
    config = resolve_ocr_provider(
        "zhongzhan_gpt",
        {
            "ZHONGZHAN_API_KEY": "legacy-key",
            "ZHONGZHAN_BASE_URL": "https://legacy.example/v1/chat/completions",
            "ZHONGZHAN_OCR_MODEL": "gpt-5.6-luna:high",
        },
    )

    assert config.provider_code == "zhongzhan_gpt"
    assert config.api_key == "legacy-key"
    assert config.model_name == "gpt-5.6-luna"
    assert config.reasoning_effort == "high"
    assert config.chat_completions_url == (
        "https://legacy.example/v1/chat/completions"
    )


def test_pdf_ocr_fallbacks_respect_claude_preference():
    providers = resolve_ocr_fallbacks(
        "zhongzhan_claude",
        {
            "ZHONGZHAN_CLAUDE_API_KEY": "claude-key",
            "SILICONFLOW_API_KEY": "sf-key",
            "ALI_BAILIAN_API_KEY": "bailian-key",
            "ZHONGZHAN_GPT_API_KEY": "gpt-key",
        },
    )

    assert [provider.provider_code for provider in providers] == [
        "zhongzhan_claude",
        "siliconflow",
        "bailian",
        "zhongzhan_gpt",
    ]


@pytest.mark.parametrize("model", ["Qwen/Qwen3-VL-32B-Instruct", "Qwen/Qwen3.8-27B",
                                   "deepseek-ai/DeepSeek-V4.1-Flash"])
@pytest.mark.parametrize("prefix", ["SILICONFLOW/", ""])
def test_draw_provider_strips_siliconflow_prefix_and_detects_images(model, prefix):
    config = resolve_draw_provider(
        prefix + model,
        {"SILICONFLOW_API_KEY": "sf-key"},
    )

    assert config.provider_code == "siliconflow"
    assert config.model_name == model
    assert config.supports_image_input is True
    assert "sf-key" not in repr(config)


@pytest.mark.parametrize("model", ["Qwen/Qwen3.5-397B-A17B", "Qwen/Qwen3.8-27B-custom",
    "deepseek-ai/DeepSeek-V4-Flash", "deepseek-ai/DeepSeek-V4.1-Pro",
    "deepseek-ai/DeepSeek-V4.1-Flash-custom", "Pro/deepseek-ai/DeepSeek-V4.1-Flash"])
def test_draw_provider_keeps_text_only_siliconflow_mode(model):
    config = resolve_draw_provider(
        model,
        {"SILICONFLOW_API_KEY": "sf-key"},
    )

    assert config.model_name == model
    assert config.supports_image_input is False


def test_siliconflow_qwen38_ocr_preserves_selected_model_and_credentials():
    config = resolve_ocr_provider("siliconflow", {
        "SILICONFLOW_API_KEY": "sf-key",
        "DEEPSEEK_API_KEY": "not-this-key",
        "SILICONFLOW_OCR_MODEL": "Qwen/Qwen3.8-27B",
    })

    assert config.provider_code == "siliconflow"
    assert config.model_name == "Qwen/Qwen3.8-27B"
    assert config.api_key == "sf-key"
    assert config.chat_completions_url == "https://api.siliconflow.cn/v1/chat/completions"
    assert config.supports_image_input is True


@pytest.mark.parametrize('model', ['deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-flash-vision-exp'])
def test_deepseek_flash_aliases_use_current_official_model_only(model):
    config = resolve_text_provider(f'DEEPSEEK/{model}:high', {'DEEPSEEK_API_KEY':'key'})
    assert config.model_name == 'deepseek-flash'
    assert config.reasoning_effort == 'high'
    assert config.raw_model == f'DEEPSEEK/{model}:high'
    assert config.chat_completions_url == 'https://api.deepseek.com/chat/completions'
    transit = resolve_text_provider(f'ZHONGZHAN_GPT/{model}', {'ZHONGZHAN_GPT_BASE_URL':'https://relay.example/v1'})
    assert transit.model_name == model


def test_deepseek_ocr_uses_own_credentials_and_defaults_to_flash():
    config = resolve_ocr_provider('deepseek', {'DEEPSEEK_API_KEY':'ds-key', 'SILICONFLOW_API_KEY':'sf-key'})
    assert (config.provider_code, config.model_name, config.api_key) == ('deepseek', 'deepseek-flash', 'ds-key')
    assert config.supports_image_input
    assert config.chat_completions_url == 'https://api.deepseek.com/chat/completions'
    assert 'ds-key' not in repr(config)
    custom = resolve_ocr_provider('deepseek', {
        'DEEPSEEK_API_KEY':'ds-key', 'DEEPSEEK_API_BASE':'https://proxy.example/v1',
        'DEEPSEEK_OCR_MODEL':'deepseek-v4-flash-vision-exp:high',
    })
    assert custom.chat_completions_url == 'https://proxy.example/v1/chat/completions'
    assert (custom.model_name, custom.reasoning_effort) == ('deepseek-flash', 'high')


def test_deepseek_pdf_ocr_is_used_when_selected_without_changing_other_fallbacks():
    environment = {'DEEPSEEK_API_KEY':'ds', 'SILICONFLOW_API_KEY':'sf', 'ALI_BAILIAN_API_KEY':'ali', 'ZHONGZHAN_GPT_API_KEY':'relay'}
    assert [p.provider_code for p in resolve_ocr_fallbacks('deepseek', environment)] == ['deepseek', 'siliconflow', 'bailian', 'zhongzhan_gpt']
    assert [p.provider_code for p in resolve_ocr_fallbacks('siliconflow', environment)] == ['siliconflow', 'bailian', 'zhongzhan_gpt']


@pytest.mark.parametrize('name', ['DEEPSEEK/deepseek-flash', 'deepseek-flash', 'DEEPSEEK/deepseek-v4-flash'])
def test_deepseek_flash_draw_provider_accepts_reference_images(name):
    config = resolve_draw_provider(name, {'DEEPSEEK_API_KEY':'ds-key'})
    assert (config.provider_code, config.model_name, config.api_key) == ('deepseek', 'deepseek-flash', 'ds-key')
    assert config.supports_image_input


def test_deepseek_pro_remains_text_only():
    assert not resolve_ocr_provider('deepseek', {'DEEPSEEK_OCR_MODEL':'deepseek-v4-pro'}).supports_image_input
    assert not resolve_draw_provider('DEEPSEEK/deepseek-v4-pro', {}).supports_image_input


def test_atlascloud_keeps_vendor_model_id_and_reports_missing_key():
    config = resolve_text_provider("ATLASCLOUD/deepseek-ai/deepseek-v4.1-flash:high", {})

    assert config.provider_code == "atlascloud"
    assert config.model_name == "deepseek-ai/deepseek-v4.1-flash"
    assert config.reasoning_effort == "high"
    assert config.api_key is None
    assert "ATLASCLOUD_API_KEY" in config.credential_label


def test_atlascloud_forwards_explicit_effort_without_vendor_specific_switches():
    config = resolve_text_provider(
        "ATLASCLOUD/deepseek-ai/deepseek-v4.1-flash:xhigh", {"ATLASCLOUD_API_KEY": "k"}
    )

    payload = apply_model_thinking_policy({"model": config.model_name}, provider=config, task="solve")

    assert payload["reasoning_effort"] == "xhigh"
    assert not {"enable_thinking", "thinking", "thinking_budget"} & set(payload)
    plain = resolve_text_provider("ATLASCLOUD/qwen/qwen3.8-27b", {"ATLASCLOUD_API_KEY": "k"})
    assert "reasoning_effort" not in apply_model_thinking_policy({}, provider=plain, task="parse")


def test_atlascloud_draw_provider_is_resolved_from_its_prefix():
    config = resolve_draw_provider(
        "ATLASCLOUD/deepseek-ai/deepseek-v4.1-flash", {"ATLASCLOUD_API_KEY": "k"}
    )

    assert config.provider_code == "atlascloud"
    assert config.model_name == "deepseek-ai/deepseek-v4.1-flash"
    assert config.api_base == "https://api.atlascloud.ai/v1"
    assert config.api_key == "k"
