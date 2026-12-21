"""Recognize a single question image or one page of a PDF task."""

import io
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image

from mathbank.ai_http import post_chat_completion
from mathbank.ai_providers import (
    MultimodalProviderConfig, apply_model_thinking_policy, apply_structured_output_policy, resolve_ocr_provider,
)
from mathbank.ai_timeouts import AI_REQUEST_TIMEOUT_SECONDS
from mathbank.asset_security import (
    MAX_OCR_IMAGE_BYTES, InvalidImageError, UploadTooLargeError, normalize_raster_image, read_stream_limited,
)
from mathbank.fillin import normalize_fillin_macro
from mathbank.math_markdown import normalize_question_math_markdown, normalize_table_math_wrappers
from mathbank.ocr_figure_review import review_single_ocr_figures, review_tikz_previews
from mathbank.ocr_illustrations import MAX_OCR_RESPONSE_CHARS, materialize_ocr_illustrations, parse_single_ocr_response
from mathbank.pdf_vision_request import completion_content, request_pdf_vision
from mathbank.prompts import (
    COMMON_OCR_PROMPT, ILLUSTRATION_BOX_PROMPT, PDF_ORIGINAL_COMMON_OCR_PROMPT, PDF_VISUAL_FIDELITY_RULE,
    SINGLE_OCR_STRUCTURED_INSTRUCTIONS, build_single_ocr_vision_prompt,
)
from mathbank.tikz_api import compile_tikz_with_label_review, draw_tikz_via_high_model
from mathbank.tikz_geometry import TikzGeometryError


def auto_crop_image(image):
    try:
        from PIL import ImageOps, ImageStat
        # 估算灰度均值，判断主色调（暗色背景还是亮色背景）
        gray = image.convert("L")
        stat = ImageStat.Stat(gray)
        mean_val = stat.mean[0]

        if mean_val < 100:  # 偏暗，可能含有大面积黑边背景
            bbox = image.getbbox()
            if bbox:
                # 留出 8 像素的边距以防文字贴边影响识别
                w, h = image.size
                left = max(0, bbox[0] - 8)
                upper = max(0, bbox[1] - 8)
                right = min(w, bbox[2] + 8)
                lower = min(h, bbox[3] + 8)
                return image.crop((left, upper, right, lower))
        elif mean_val > 220:  # 偏亮，可能含有大面积白边背景
            inverted = ImageOps.invert(image.convert("RGB"))
            bbox = inverted.getbbox()
            if bbox:
                w, h = image.size
                left = max(0, bbox[0] - 8)
                upper = max(0, bbox[1] - 8)
                right = min(w, bbox[2] + 8)
                lower = min(h, bbox[3] + 8)
                return image.crop((left, upper, right, lower))
    except Exception as e:
        print(f"[Auto Crop] 裁剪失败，返回原图. Error: {str(e)}")
    return image


def ocr_via_provider(
    image_path: str,
    provider: MultimodalProviderConfig,
    include_illustration_box: bool = False,
    *, pdf_page: bool = False, single_question_layout: bool = False, check_cancelled=lambda: None,
    report_attempt=lambda _event: None, page_index: int = None,
    on_response=None,
) -> str:
    """Use one resolved multimodal provider for formula and text OCR."""
    import base64

    if not provider.supports_image_input:
        raise ValueError(
            f"{provider.provider_label} 模型 {provider.model_name} 不支持图像输入，"
            "请在默认公式识图模型中选择支持图片的模型。"
        )

    print(
        f"[OCR Flow] 正在向 {provider.provider_label} 提交多模态识别任务: "
        f"{image_path} (模型: {provider.model_name})..."
    )
    try:
        with open(image_path, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
    except Exception as e:
        raise RuntimeError(f"读取并对图片进行 Base64 编码失败: {str(e)}")

    if pdf_page and single_question_layout:
        raise ValueError("PDF 页面识别不能使用单题配图协议。")
    prompt = (build_single_ocr_vision_prompt() if single_question_layout else
              PDF_ORIGINAL_COMMON_OCR_PROMPT if pdf_page else COMMON_OCR_PROMPT)
    if pdf_page:
        prompt += PDF_VISUAL_FIDELITY_RULE
    if include_illustration_box and not single_question_layout:
        prompt += ILLUSTRATION_BOX_PROMPT

    payload = {
        "model": provider.model_name,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{encoded_string}"
                        }
                    }
                ]
            }
        ],
        "stream": False
    }

    if single_question_layout:
        payload["max_tokens"] = 16384
    payload = apply_model_thinking_policy(
        payload,
        provider=provider,
        task="ocr",
    )
    if single_question_layout:
        payload = apply_structured_output_policy(
            payload, provider=provider,
            system_instruction=SINGLE_OCR_STRUCTURED_INSTRUCTIONS,
        )

    if pdf_page:
        def validate(body):
            return {"markdown": completion_content(body, "PDF 页面识别", max_chars=200_000,
                                                   allow_missing_finish=True).strip()}
        result = request_pdf_vision(
            provider, payload, post=post_chat_completion, validate=validate,
            label="PDF 页面识别", stage="page_ocr", page_index=page_index,
            check_cancelled=check_cancelled, report_attempt=report_attempt,
            **({"on_response": on_response} if on_response is not None else {}),
        )
        return result["markdown"]

    timeout = AI_REQUEST_TIMEOUT_SECONDS
    # Chat-completion POSTs are not idempotent: a read timeout can happen after
    # the provider has accepted (and billed) the request.  Do not automatically
    # send the same image two or three times.  The shared transport still
    # retries a connection-establishment failure where no response was read.
    response = post_chat_completion(
        provider,
        payload,
        timeout=timeout,
        check_status=False,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"{provider.provider_label} API 识别失败: HTTP {response.status_code}"
        )

    res_json = response.json()
    if single_question_layout:
        return completion_content(res_json, "单题图文识别", max_chars=MAX_OCR_RESPONSE_CHARS,
                                  allow_missing_finish=True).strip()
    try:
        choices = res_json.get("choices", [])
        if choices and len(choices) > 0:
            content = choices[0].get("message", {}).get("content", "")
            return content.strip()
        else:
            raise RuntimeError(
                f"{provider.provider_label} 返回的数据中未包含 Choices 结果。"
            )
    except Exception as e:
        raise RuntimeError(
            f"解析 {provider.provider_label} 响应数据失败: {str(e)}"
        )


def ocr_pdf_page_image(image_path: str, *, check_cancelled=lambda: None,
                       report_attempt=lambda _event: None, page_index: int = None, on_response=None) -> str:
    """PDF pages share the configured provider's bounded retry budget."""
    check_cancelled()
    prefer_engine = os.getenv("OCR_PREFER_ENGINE", "siliconflow")
    provider = resolve_ocr_provider(prefer_engine)
    if not provider.api_key or not provider.chat_completions_url:
        raise ValueError("PDF 页面识别所用的识图服务未配置，请在系统设置中配置所选平台。")
    return ocr_via_provider(image_path, provider, pdf_page=True, check_cancelled=check_cancelled,
                            report_attempt=report_attempt, page_index=page_index,
                            **({"on_response": on_response} if on_response is not None else {}))


def create_ocr_router(*, uploads_dir: str | Path, upload_url_prefix: str, verification_slot) -> APIRouter:
    router = APIRouter()

    @router.post('/api/ocr')
    def ocr_formula(
        file: UploadFile = File(...),
        engine: str = Form(None),
        skip_tikz: bool = Form(False)
    ):
        import re
        temp_filepath = None
        try:
            # OCR route is synchronous and runs in FastAPI's worker pool.  Stream
            # only up to the endpoint cap, then fully decode/re-encode the image.
            file_bytes = read_stream_limited(file.file, MAX_OCR_IMAGE_BYTES)
            normalized = normalize_raster_image(file_bytes)
            image = Image.open(io.BytesIO(normalized.data)).convert("RGB")

            # 1. 运行自适应图像去噪/自动切边预处理
            image = auto_crop_image(image)

            # 将裁剪后的图片保存为持久化 OCR 文件，未来可作为题目配图
            filename = f"ocr_original_{uuid.uuid4().hex[:12]}.png"
            temp_filepath = os.path.join(uploads_dir, filename)
            image.save(temp_filepath, format="PNG")

            # 确定调用的具体引擎。
            # 临时传参 engine 取值: default, siliconflow, simpletex, ali_bailian
            if not engine or engine == "default":
                engine = os.getenv("OCR_PREFER_ENGINE", "siliconflow")

            print(f"[OCR Flow] 当前决策分配识图引擎: {engine}")

            latex_content = None
            confidence = 0.95
            provider = ""

            known_ocr_engines = {
                "deepseek",
                "siliconflow",
                "ali_bailian",
                "bailian",
                "zhongzhan",
                "zhongzhan_gpt",
                "zhongzhan_claude",
            }
            if engine in known_ocr_engines:
                ocr_provider = resolve_ocr_provider(engine)
                if ocr_provider.api_key and ocr_provider.api_key.strip():
                    try:
                        with verification_slot:
                            latex_content = ocr_via_provider(
                                temp_filepath,
                                ocr_provider,
                                single_question_layout=True,
                            )
                        confidence = 0.99
                        provider = (
                            f"{ocr_provider.provider_label} "
                            f"({ocr_provider.model_name})"
                        )
                    except Exception as e:
                        print(
                            f"[{ocr_provider.provider_label} 识别失败] "
                            f"发生异常: {str(e)}"
                        )
                else:
                    print(
                        f"[OCR Flow Warning] 未配置 {ocr_provider.credential_label}，"
                        "当前识图引擎无法启动！"
                    )

            if not latex_content:
                raise RuntimeError("当前分配的识图引擎无法启动或识别失败。请检查系统设置中所选识图平台的 API Key、模型名称和接口地址。")

            recognized = parse_single_ocr_response(latex_content)
            recognized = review_single_ocr_figures(recognized, temp_filepath, ocr_provider,
                                                   post=post_chat_completion, semaphore=verification_slot)
            prefer_draw = os.getenv("PREFER_DRAW_MODEL", "Qwen/Qwen3-VL-32B-Instruct")

            def draw_one(crop_path, text_context, instruction):
                return draw_tikz_via_high_model(
                    crop_path, prefer_draw, latex_content=text_context,
                    instruction=instruction, require_image_support=True,
                )

            def compile_one(code):
                preview = compile_tikz_with_label_review(
                    code, context=recognized["markdown"], adjust=True,
                    uploads_dir=uploads_dir, upload_url_prefix=upload_url_prefix,
                )
                if preview.collisions:
                    (Path(uploads_dir) / Path(preview.image_path).name).unlink(missing_ok=True)
                    raise TikzGeometryError("图中点名与线条重叠。")
                return preview

            figures = materialize_ocr_illustrations(
                recognized, image, skip_tikz=skip_tikz, upload_root=uploads_dir,
                url_prefix=upload_url_prefix, draw=draw_one, compile_tikz=compile_one,
                require_review=True, verified_crops=recognized["_verified_crops"],
            )
            figures = review_tikz_previews(figures, ocr_provider, upload_root=uploads_dir,
                                           url_prefix=upload_url_prefix, summary=recognized["illustration_review"],
                                           post=post_chat_completion, semaphore=verification_slot)
            # Source slots are filled before math repair; neither protocol IDs nor
            # JSON syntax can be reinterpreted as naked mathematical expressions.
            latex_content = figures["markdown"].replace("\\,", "").replace("\\!", "")
            latex_content = normalize_fillin_macro(latex_content)
            latex_content = normalize_table_math_wrappers(latex_content)
            latex_content = normalize_question_math_markdown(latex_content)
            first_asset = figures["tikz_assets"][0] if figures["tikz_assets"] else {}

            # 将 temp_filepath 置为 None，避免在 finally 块中被删除
            saved_filepath = temp_filepath
            temp_filepath = None

            return {
                "status": "success",
                "latex": latex_content,
                "confidence": confidence,
                "provider": provider,
                "image_path": f"/{upload_url_prefix}/{os.path.basename(saved_filepath)}",
                "tikz_code": first_asset.get("tikz_code"),
                "tikz_image_path": first_asset.get("image_path"),
                "illustrations": figures["illustrations"],
                "tikz_assets": figures["tikz_assets"],
                "image_layouts": figures["image_layouts"],
                "warnings": figures["warnings"],
                "illustration_review": figures["illustration_review"],
            }
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"公式识图失败: 图片不能超过 {MAX_OCR_IMAGE_BYTES // (1024 * 1024)}MB。"},
                status_code=413,
            )
        except InvalidImageError as e:
            return JSONResponse(
                content={"status": "error", "message": f"公式识图失败: {str(e)}"},
                status_code=400,
            )
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"公式识图失败: {str(e)}"},
                status_code=500
            )
        finally:
            # 确保清理临时文件
            if temp_filepath and os.path.exists(temp_filepath):
                try:
                    os.remove(temp_filepath)
                except Exception as e_cleanup:
                    print(f"[OCR Flow Cleanup Error] 无法删除临时文件 {temp_filepath}: {str(e_cleanup)}")

    return router
