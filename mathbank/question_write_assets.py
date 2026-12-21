"""Asset validation, promotion and cleanup for question writes."""

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from mathbank.asset_lifecycle import (
    AssetLifecycleError, quarantine_asset, restore_asset, serialize_asset_lifecycle,
)
from mathbank.asset_security import (
    AssetSecurityError, normalize_answer_tikz_assets, normalize_content_tikz_assets,
    normalize_optional_upload_asset_reference, normalize_upload_asset_reference,
    normalize_upload_asset_references, resolve_upload_asset,
)
from mathbank.database import Question
from mathbank.question_assets import (
    embedded_question_assets, rewrite_question_asset_paths, rewrite_structured_asset_paths, structured_question_assets,
)


@serialize_asset_lifecycle
def rollback_question_asset_promotions(promotions: list[tuple[Path, Path]]) -> None:
    """Best-effort compensation when a DB transaction rejects promoted files."""

    for source, destination in reversed(promotions):
        try:
            # Only newly created copies are logged. Reused permanent files
            # can belong to another committed question and are never removed.
            if destination.is_file() and source.is_file():
                destination.unlink()
        except OSError as exc:
            print(f"[Storage Rollback] Failed to restore a promoted asset: {type(exc).__name__}")


@dataclass(frozen=True)
class QuestionWriteAssets:
    """Use one upload directory and URL prefix throughout a question write."""

    uploads_dir: str | Path
    upload_url_prefix: str
    temp_upload_dir: str | Path

    def referenced_question_assets(self, db: Session) -> set[Path]:
        """Resolve every stored question image reference with one database query."""

        resolved_references: set[Path] = set()
        rows = db.query(
            Question._image_paths,
            Question.content,
            Question.answer_markdown,
            Question.review,
            Question._content_tikz_assets,
            Question._answer_tikz_assets,
            Question.tikz_reference_image_path,
        ).yield_per(250)
        for raw_paths, content, answer_markdown, review, content_assets, answer_assets, legacy_reference in rows:
            references = []
            try:
                parsed = json.loads(raw_paths or "[]")
                if not isinstance(parsed, list):
                    raise ValueError("题目图片清单不是数组，已停止清理")
                references.extend(parsed)
                references.extend(structured_question_assets(
                    content_assets, answer_assets, legacy_reference=legacy_reference,
                ))
            except (TypeError, ValueError) as exc:
                raise ValueError("题目图片记录损坏，已停止清理") from exc
            references.extend(embedded_question_assets(content, answer_markdown, review))
            references.extend(
                re.findall(
                    r'/static/(?:uploads|test_uploads)/[a-zA-Z0-9_./-]+',
                    f"{content or ''}\n{answer_markdown or ''}",
                )
            )
            for reference in references:
                try:
                    resolved = resolve_upload_asset(
                        reference,
                        uploads_dir=self.uploads_dir,
                        url_prefix=self.upload_url_prefix,
                        require_file=False,
                    )
                except AssetSecurityError:
                    continue
                resolved_references.add(resolved)
        return resolved_references

    @serialize_asset_lifecycle
    def delete_unreferenced_question_assets(self, db: Session, references) -> int:
        """Retain committed-away images recoverably after checking every reference."""

        candidates: set[Path] = set()
        for reference in set(references or []):
            try:
                candidates.add(
                    resolve_upload_asset(
                        reference,
                        uploads_dir=self.uploads_dir,
                        url_prefix=self.upload_url_prefix,
                        require_file=False,
                    )
                )
            except AssetSecurityError:
                print("[Storage Cleanup] Skipped an invalid legacy image path.")

        if not candidates:
            return 0
        referenced = self.referenced_question_assets(db)
        removed = 0
        for candidate in candidates:
            try:
                if candidate not in referenced:
                    relative = candidate.relative_to(Path(self.uploads_dir).resolve()).as_posix()
                    removed += int(quarantine_asset(
                        f"/{self.upload_url_prefix}/{relative}", uploads_dir=self.uploads_dir,
                        url_prefix=self.upload_url_prefix, reason="question-reference-removed",
                    ))
            except (OSError, AssetLifecycleError):
                print("[Storage Cleanup] Skipped an unavailable legacy image path.")
        return removed

    @serialize_asset_lifecycle
    def promote_question_temp_assets(
        self,
        content: str,
        answer_markdown: str,
        image_paths_list: list,
        *,
        promotion_log: list[tuple[Path, Path]] | None = None,
        path_map: dict[str, str] | None = None,
    ) -> tuple:
        """Copy temporary images durably, preserving drafts and shared import cards."""

        if not isinstance(image_paths_list, list):
            raise AssetSecurityError("image_paths 必须是插图路径数组。")

        embedded_paths = embedded_question_assets(content, answer_markdown)
        all_references = [value for value in image_paths_list if value] + embedded_paths

        # Validate the complete set before moving anything.  A bad second path must
        # not leave the first path half-promoted.
        canonical_by_input: dict[str, str] = {}
        resolved_by_canonical: dict[str, Path] = {}
        for reference in all_references:
            canonical = normalize_upload_asset_reference(
                reference,
                uploads_dir=self.uploads_dir,
                url_prefix=self.upload_url_prefix,
            )
            canonical_by_input[reference] = canonical
            resolved_by_canonical.setdefault(
                canonical,
                resolve_upload_asset(
                    canonical,
                    uploads_dir=self.uploads_dir,
                    url_prefix=self.upload_url_prefix,
                ),
            )

        upload_root = Path(self.uploads_dir).resolve()
        temp_root = Path(self.temp_upload_dir).resolve()
        promoted_by_canonical: dict[str, str] = {}
        for canonical, source in resolved_by_canonical.items():
            if source.parent == temp_root:
                destination_url = f"/{self.upload_url_prefix}/{source.name}"
                destination = resolve_upload_asset(
                    destination_url,
                    uploads_dir=upload_root,
                    url_prefix=self.upload_url_prefix,
                    require_file=False,
                )
                # A previous card may already have copied this same shared image.
                # Reuse only byte-identical content and never overwrite a collision.
                restore_asset(destination, uploads_dir=upload_root)
                if destination.exists():
                    with source.open("rb") as original, destination.open("rb") as existing:
                        while True:
                            left, right = original.read(1024 * 1024), existing.read(1024 * 1024)
                            if left != right:
                                raise AssetSecurityError("目标插图文件已存在且内容不同，已停止覆盖。")
                            if not left:
                                break
                else:
                    # Exclusive creation plus the lifecycle lock makes rollback
                    # ownership unambiguous even under concurrent batch imports.
                    output = destination.open("xb")
                    try:
                        with output, source.open("rb") as original:
                            shutil.copyfileobj(original, output)
                            output.flush()
                            os.fsync(output.fileno())
                    except Exception:
                        destination.unlink(missing_ok=True)
                        raise
                    if promotion_log is not None:
                        promotion_log.append((source, destination))
                promoted_by_canonical[canonical] = normalize_upload_asset_reference(
                    destination_url,
                    uploads_dir=upload_root,
                    url_prefix=self.upload_url_prefix,
                )
            elif source.is_relative_to(upload_root):
                promoted_by_canonical[canonical] = canonical
            else:  # Defensive; resolve_upload_asset should already make this impossible.
                raise AssetSecurityError("临时插图越出了上传目录。")

        replacements: dict[str, str] = {}
        for original, canonical in canonical_by_input.items():
            promoted = promoted_by_canonical[canonical]
            replacements[original] = promoted
            replacements[canonical] = promoted

        new_content = rewrite_question_asset_paths(content, replacements)
        new_answer = rewrite_question_asset_paths(answer_markdown, replacements)
        if path_map is not None:
            path_map.update({old: new for old, new in replacements.items() if old != new})

        updated_paths: list[str] = []
        for original in image_paths_list:
            if not original:
                continue
            promoted = promoted_by_canonical[canonical_by_input[original]]
            if promoted not in updated_paths:
                updated_paths.append(promoted)

        for embedded in embedded_paths:
            promoted = promoted_by_canonical[canonical_by_input[embedded]]
            if promoted not in updated_paths:
                updated_paths.append(promoted)

        return new_content, new_answer, updated_paths

    def prepare_question_assets(
        self,
        content: str,
        answer_markdown: str,
        image_paths: str,
        content_tikz_assets: Optional[str],
        tikz_reference_image_path: str,
        answer_tikz_assets: str,
        tikz_code: str = "",
        *,
        review: str = "",
        promotion_log: list[tuple[Path, Path]],
        path_map: dict[str, str] | None = None,
    ) -> tuple[
        str,
        str,
        list[str],
        str,
        str,
        list[dict[str, str]],
        list[dict[str, str]],
    ]:
        """Promote and validate all visible and AI-only assets in one policy path."""

        parsed_img_paths = json.loads(image_paths) if image_paths else []
        if not isinstance(parsed_img_paths, list):
            raise AssetSecurityError("image_paths 必须是插图路径数组。")
        parsed_img_paths.extend(embedded_question_assets(review))
        parsed_img_paths.extend(structured_question_assets(
            content_tikz_assets, answer_tikz_assets,
            legacy_reference=tikz_reference_image_path,
        ))
        replacements: dict[str, str] = {}
        content, answer_markdown, parsed_img_paths = self.promote_question_temp_assets(
            content,
            answer_markdown,
            parsed_img_paths,
            promotion_log=promotion_log,
            path_map=replacements,
        )
        if path_map is not None:
            path_map.update(replacements)
        content_tikz_assets = rewrite_structured_asset_paths(content_tikz_assets, replacements)
        answer_tikz_assets = rewrite_structured_asset_paths(answer_tikz_assets, replacements)
        tikz_reference_image_path = replacements.get(tikz_reference_image_path, tikz_reference_image_path)
        parsed_img_paths = normalize_upload_asset_references(
            parsed_img_paths,
            uploads_dir=self.uploads_dir,
            url_prefix=self.upload_url_prefix,
        )
        parsed_answer_tikz_assets = normalize_answer_tikz_assets(
            answer_tikz_assets,
            allowed_image_paths=parsed_img_paths,
            uploads_dir=self.uploads_dir,
            url_prefix=self.upload_url_prefix,
        )
        if content_tikz_assets is None:
            # Compatibility for clients and existing drafts created before v5.
            parsed_content_tikz_assets: list[dict[str, str]] = []
            parsed_tikz_code = str(tikz_code or "").strip()
            parsed_tikz_reference_image_path = normalize_optional_upload_asset_reference(
                tikz_reference_image_path,
                allowed_image_paths=parsed_img_paths,
                uploads_dir=self.uploads_dir,
                url_prefix=self.upload_url_prefix,
            )
        else:
            parsed_content_tikz_assets = normalize_content_tikz_assets(
                content_tikz_assets,
                allowed_image_paths=parsed_img_paths,
                uploads_dir=self.uploads_dir,
                url_prefix=self.upload_url_prefix,
            )
            first_content_asset = (
                parsed_content_tikz_assets[0] if parsed_content_tikz_assets else {}
            )
            parsed_tikz_code = str(first_content_asset.get("tikz_code") or "")
            parsed_tikz_reference_image_path = str(
                first_content_asset.get("reference_image_path") or ""
            )
        return (
            content,
            answer_markdown,
            parsed_img_paths,
            parsed_tikz_code,
            parsed_tikz_reference_image_path,
            parsed_content_tikz_assets,
            parsed_answer_tikz_assets,
        )
