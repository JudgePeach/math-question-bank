//! Bounded v3 recall. A partial scan must always be visible to the editor.
use super::*;
use mathbank_assets::{reader, Assets};
use mathbank_search::{
    compare, details, fingerprint, scan, Comparison, Fingerprint, Input, Level, FINGERPRINT_VERSION,
};

fn fields(q: &Value, k: &str) -> Result<Vec<Value>> {
    if q[k].is_null() || q[k] == "" {
        return Ok(Vec::new());
    }
    decode(&q[k])?.as_array().cloned().ok_or_else(invalid)
}

fn pictures(q: &Value) -> Result<(Vec<String>, Vec<String>)> {
    let roles = details::image_roles(q);
    let mut visible = Vec::new();
    let mut answers = Vec::new();
    for path in fields(q, "image_paths")? {
        let url = path.as_str().unwrap_or_default().trim();
        if url.is_empty() {
            continue;
        }
        let key = format!("/{}", url.trim_start_matches('/'));
        let roles = roles.get(&key).map_or(&[][..], Vec::as_slice);
        if roles.iter().any(|r| r == "reference") || (roles.len() == 1 && roles[0] == "review") {
            continue;
        }
        let answer = text(q, "answer_markdown").contains(url);
        if !answer {
            visible.push(url.to_owned())
        }
        if answer || roles.iter().any(|r| r == "answer") {
            answers.push(url.to_owned())
        }
    }
    Ok((visible, answers))
}
pub(super) fn visible(q: &Value) -> Result<Vec<String>> {
    Ok(pictures(q)?.0)
}

pub(in crate::library) fn prepare(
    library: &Library,
    q: &Value,
    incoming: bool,
) -> Result<(Fingerprint, Vec<String>)> {
    let mut input = Input {
        content: text(q, "content").to_owned(),
        question_type: text(q, "question_type").to_owned(),
        answer_markdown: text(q, "answer_markdown").to_owned(),
        ..Default::default()
    };
    if incoming {
        input.content = fillin::normalize(&input.content);
        if input.content.trim().is_empty()
            || input.content.chars().count() > 200_000
            || input.answer_markdown.chars().count() > 500_000
        {
            return Err(bad("题干为空或单题内容过长"));
        }
        for k in ["image_paths", "content_tikz_assets", "answer_tikz_assets"] {
            if fields(q, k)?.len() > 50 {
                return Err(bad("单题插图超过 50 项"));
            }
        }
    }
    let (visible, answers) = pictures(q)?;
    let assets = Assets::from(&library.project);
    let signature = |path: &String| {
        reader::signature(&assets, path, library.policy.image_pixels.into())
            .map(|a| a.1)
            .unwrap_or_default()
    };
    input.visible_image_signatures = visible.iter().map(signature).collect();
    input.answer_asset_signatures = answers.iter().map(signature).collect();
    for (field, out) in [
        ("content_tikz_assets", &mut input.tikz_signatures),
        ("answer_tikz_assets", &mut input.answer_asset_signatures),
    ] {
        out.extend(
            fields(q, field)?
                .iter()
                .filter_map(|a| images::tikz(text(a, "tikz_code"))),
        );
    }
    if input.tikz_signatures.is_empty() {
        input
            .tikz_signatures
            .extend(images::tikz(text(q, "tikz_code")))
    }
    Ok((fingerprint(&input), visible))
}

fn recall(
    c: &Connection,
    f: &Fingerprint,
    exclude: Option<i64>,
    budget: usize,
    previous: Option<&[i64]>,
    partial: &mut bool,
) -> Result<Vec<i64>> {
    let mut ids = vec![];
    if previous.is_none() {
        let mut stmt=c.prepare_cached("SELECT question_id FROM question_fingerprints WHERE fingerprint_version=?1 AND exact_hash=?2
            AND (?3 IS NULL OR question_id<>?3) LIMIT ?4")?;
        ids = stmt
            .query_map(
                params![
                    FINGERPRINT_VERSION,
                    f.exact_hash,
                    exclude,
                    budget as i64 + 1
                ],
                |r| r.get::<_, i64>(0),
            )?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if ids.len() >= budget {
            *partial |= ids.len() > budget;
            ids.truncate(budget);
            return Ok(ids);
        }
    }
    let low = (f.token_count * 55 / 100).max(1);
    let high = low.max(f.token_count * 18 / 10 + 4);
    let mut hits = HashMap::<i64, usize>::new();
    let skip = json!(previous.unwrap_or_default()).to_string();
    for band in 0..8 {
        let (prefix, v) = if previous.is_some() {
            if f.text_bands[band] == "ffffffffffffffff" || f.text_bands[band].is_empty() {
                continue;
            }
            (
                "text_",
                rusqlite::types::Value::Text(f.text_bands[band].clone()),
            )
        } else {
            ("", rusqlite::types::Value::Integer(f.bands[band].into()))
        };
        let mut stmt=c.prepare_cached(&format!("SELECT question_id FROM question_fingerprints WHERE fingerprint_version=?1
          AND {prefix}band{band}=?2 AND token_count BETWEEN ?3 AND ?4 AND (?5 IS NULL OR question_id<>?5)
          AND question_id NOT IN (SELECT value FROM json_each(?6)) LIMIT ?7"))?;
        for (pos, id) in stmt
            .query_map(
                params![
                    FINGERPRINT_VERSION,
                    v,
                    low as i64,
                    high as i64,
                    exclude,
                    skip,
                    budget as i64 + 1
                ],
                |r| r.get::<_, i64>(0),
            )?
            .enumerate()
        {
            let id = id?;
            if pos == budget {
                *partial = true;
                break;
            }
            if !ids.contains(&id) {
                *hits.entry(id).or_default() += 1;
            }
        }
    }
    let mut hits = hits.into_iter().collect::<Vec<_>>();
    hits.sort_unstable_by_key(|&(id, n)| (std::cmp::Reverse(n), id));
    *partial |= ids.len() + hits.len() > budget;
    ids.extend(hits.into_iter().take(budget - ids.len()).map(|x| x.0));
    Ok(ids)
}

fn evidence(pair: &Comparison) -> Value {
    let mut value = json!(pair);
    value["level"] = json!(pair.classification);
    value["requires_human_review"] = (pair.classification != Level::None).into();
    value
}
struct Candidate {
    fp: Fingerprint,
    preview: Value,
}
impl Candidate {
    fn new(service: &Library, q: &Value) -> Result<Self> {
        let (fp, pictures) = prepare(service, q, false)?;
        let content = text(q, "content");
        let preview = json!({"id":q["id"],"content":content.chars().take(500).collect::<String>(),
            "content_truncated":content.chars().count()>500,"source":text(q,"source"),"question_type":text(q,"question_type"),
            "has_answer":!text(q,"answer_markdown").trim().is_empty(),"image_count":pictures.len(),
            "image_paths":pictures.into_iter().take(4).collect::<Vec<_>>(),"snapshot_hash":fp.content_revision_hash});
        Ok(Self { fp, preview })
    }
}

pub(in crate::library) fn check(
    c: &Connection,
    service: &Library,
    payload: &Value,
) -> Result<Value> {
    let items = array(&payload["items"], 500)?;
    if items.is_empty() {
        return Err(bad("items 必须是非空题目数组"));
    }
    let limit = payload
        .get("max_candidates")
        .filter(|v| !v.is_null() && **v != 0)
        .map(integer)
        .transpose()?
        .unwrap_or(5)
        .clamp(1, 10) as usize;
    let mut total_size = 0;
    let mut keys = Vec::new();
    let mut exclusions = Vec::new();
    let mut fingerprints = Vec::new();
    for (idx, q) in items.iter().enumerate() {
        let key = match &q["client_key"] {
            Value::String(s) if !s.is_empty() => s.clone(),
            Value::Number(n) if n.as_i64() != Some(0) => n.to_string(),
            _ => idx.to_string(),
        };
        if key.chars().count() > 128 {
            return Err(bad("client_key 过长"));
        }
        keys.push(key);
        total_size +=
            text(q, "content").chars().count() + text(q, "answer_markdown").chars().count();
        if total_size > 5_000_000 {
            return Err(bad("本次查重内容总量过大"));
        }
        let exclude = q
            .get("exclude_id")
            .filter(|s| !s.is_null() && **s != "")
            .map(integer)
            .transpose()?;
        if exclude.is_some_and(|n| n <= 0) {
            return Err(bad("exclude_id 必须是正整数"));
        }
        exclusions.push(exclude);
        fingerprints.push(prepare(service, q, true)?.0);
    }
    let batch = scan(&fingerprints, 256, 128).map_err(|_| invalid())?;
    let complete = batch.truncated_bucket_count == 0 && batch.dropped_candidate_pair_count == 0;
    let mut local = vec![Vec::new(); items.len()];
    let mut levels = vec![Level::None; items.len()];
    let mut review = vec![false; items.len()];
    for pair in batch.groups.iter().flat_map(|g| &g.comparisons) {
        for (i, j) in [
            (pair.left_index, pair.right_index),
            (pair.right_index, pair.left_index),
        ] {
            let mut data = evidence(&pair.comparison);
            data["other_index"] = j.into();
            data["other_client_key"] = keys[j].clone().into();
            levels[i] = levels[i].max(pair.comparison.classification);
            review[i] |= pair.comparison.needs_visual_review;
            local[i].push(data);
        }
    }
    let mut partial = false;
    let mut cache = HashMap::<i64, Candidate>::new();
    let mut result = vec![];
    let mut sequence = None;
    for (i, f) in fingerprints.iter().enumerate() {
        let budget = (limit * 8).max(20);
        let primary = recall(c, f, exclusions[i], budget / 2, None, &mut partial)?;
        let mut ranked = vec![];
        for fallback in [false, true] {
            let ids = if fallback {
                recall(
                    c,
                    f,
                    exclusions[i],
                    budget - primary.len(),
                    Some(&primary),
                    &mut partial,
                )?
            } else {
                primary.clone()
            };
            let missing: Vec<_> = ids
                .iter()
                .copied()
                .filter(|id| !cache.contains_key(id))
                .collect();
            if !missing.is_empty() {
                for row in details::read_rows(c, &missing)? {
                    cache.insert(
                        row["id"].as_i64().ok_or_else(invalid)?,
                        Candidate::new(service, &row)?,
                    );
                }
            }
            for id in ids {
                let Some(candidate) = cache.get(&id) else {
                    continue;
                };
                let pair = compare(f, &candidate.fp);
                if pair.classification != Level::None {
                    ranked.push((id, pair))
                }
            }
            if !ranked.is_empty() {
                break;
            }
        }
        ranked.sort_by(|(a, x), (b, y)| {
            y.classification
                .cmp(&x.classification)
                .then_with(|| y.score.total_cmp(&x.score))
                .then(a.cmp(b))
        });
        let mut candidates = vec![];
        for (id, pair) in ranked.into_iter().take(limit) {
            let mut candidate = cache[&id].preview.clone();
            if sequence.is_none() {
                sequence = Some(details::sequence_map(c)?)
            }
            candidate["seq_num"] = json!(sequence.as_ref().and_then(|s| s.get(&id)));
            candidate
                .as_object_mut()
                .unwrap()
                .extend(evidence(&pair).as_object().unwrap().clone());
            levels[i] = levels[i].max(pair.classification);
            review[i] |= pair.needs_visual_review;
            candidates.push(candidate);
        }
        if cache.len() > 512 {
            cache.clear()
        }
        result.push(
            json!({"client_key":keys[i],"snapshot_hash":f.content_revision_hash,"level":levels[i],
          "candidates":candidates,"batch_matches":local[i],"needs_visual_review":review[i]}),
        );
    }
    let (total,indexed)=c.query_row("SELECT (SELECT count(*) FROM questions),count(*) FROM question_fingerprints WHERE fingerprint_version=?",
        [FINGERPRINT_VERSION],|r|Ok((r.get::<_,i64>(0)?,r.get::<_,i64>(1)?)))?;
    let coverage = if total == 0 {
        1.0
    } else {
        ((indexed as f64 / total as f64).min(1.0) * 1e6).round_ties_even() / 1e6
    };
    let mut status = json!({"ready":indexed>=total&&complete&&!partial,"total":total,"indexed":indexed,
      "coverage":coverage,"fingerprint_version":FINGERPRINT_VERSION});
    if !complete {
        status["warning"] = "批内近似候选过多，结果可能不完整".into()
    } else if partial {
        status["warning"] = "近似候选分桶过宽，已为保持速度停止扩展；本次结果可能不完整。".into()
    }
    Ok(
        json!({"status":"success","index":status,"items":result,"batch_diagnostics":{"index_complete":complete,
      "candidate_pair_count":batch.candidate_pair_count,"compared_pair_count":batch.compared_pair_count,
      "truncated_bucket_count":batch.truncated_bucket_count,"dropped_candidate_pair_count":batch.dropped_candidate_pair_count}}),
    )
}
