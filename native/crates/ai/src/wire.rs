//! Bounded incremental Chat/Responses wire decoding. A partial answer is
//! never converted to success, nor does parsing initiate another request.
use super::{provider::Protocol, Error};
use serde_json::{json, Value};
pub const MAX_BYTES: usize = 8 << 20;
pub fn responses_payload(p: &Value) -> Value {
    let mut r = json!({"model":p["model"],"store":false,"stream":true});
    let mut input = vec![];
    let mut instructions = vec![];
    for m in p["messages"].as_array().into_iter().flatten() {
        if m["role"] == "system" {
            instructions.push(m["content"].as_str().unwrap_or(""));
            continue;
        }
        let content=match m["content"].as_array(){None=>m["content"].clone(),Some(a)=>Value::Array(a.iter().map(|part|
            if part["type"]=="text"{json!({"type":"input_text","text":part["text"]})}
            else{json!({"type":"input_image","image_url":part["image_url"]["url"],"detail":part["image_url"].get("detail").and_then(Value::as_str).unwrap_or("auto")})}).collect())};
        input.push(json!({"role":m["role"],"content":content}));
    }
    r["instructions"] = instructions.join("\n\n").into();
    r["input"] = input.into();
    if let Some(limit) = p
        .get("max_completion_tokens")
        .or_else(|| p.get("max_tokens"))
    {
        r["max_output_tokens"] = limit.clone()
    }
    if let Some(e) = p.get("reasoning_effort") {
        r["reasoning"] = json!({"effort":e})
    }
    if let Some(fmt) = p.get("response_format") {
        r["text"] = json!({"format":fmt})
    }
    r
}
#[derive(Default, Debug)]
pub struct Answer {
    pub text: String,
    pub reasoning: String,
    pub completion_tokens: Option<u64>,
    pub reasoning_tokens: Option<u64>,
}
fn usage(a: &mut Answer, v: &Value, protocol: Protocol) {
    let (total, details) = if protocol == Protocol::Chat {
        ("completion_tokens", "completion_tokens_details")
    } else {
        ("output_tokens", "output_tokens_details")
    };
    if let Some(n) = v[total].as_u64() {
        a.completion_tokens = Some(n)
    }
    if let Some(n) = v[details]["reasoning_tokens"].as_u64() {
        a.reasoning_tokens = Some(n)
    }
}
/// Legacy UI estimate used until the supplier reports authoritative usage.
pub fn estimate(text: &str) -> u64 {
    let (mut cjk, mut other) = (0u64, 0u64);
    for c in text.chars() {
        if matches!(c as u32,0x4e00..=0x9fff|0x3000..=0x303f|0xff00..=0xffef) {
            cjk += 1
        } else {
            other += 1
        }
    }
    (24 * cjk + 5 * other).div_ceil(20)
}
fn strval<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or_default()
}
fn final_response(body: &Value) -> Result<String, Error> {
    if body["status"] != "completed" || !body["error"].is_null() {
        return Err(Error::Incomplete);
    }
    let mut out = String::new();
    for item in body["output"].as_array().ok_or(Error::Incomplete)? {
        if item["type"] != "message" {
            continue;
        }
        for p in item["content"].as_array().ok_or(Error::Incomplete)? {
            if p["type"] == "refusal" {
                return Err(Error::Refused);
            }
            if p["type"] == "output_text" {
                out += p["text"].as_str().ok_or(Error::Incomplete)?
            }
        }
    }
    Ok(out)
}
pub fn ordinary(protocol: Protocol, bytes: &[u8]) -> Result<Answer, Error> {
    let v: Value = serde_json::from_slice(bytes).map_err(|_| Error::Incomplete)?;
    if protocol == Protocol::Responses {
        let text = final_response(&v)?;
        if text.trim().is_empty() {
            return Err(Error::Incomplete);
        }
        let mut answer = Answer {
            text,
            ..Default::default()
        };
        usage(&mut answer, &v["usage"], protocol);
        return Ok(answer);
    }
    let c = &v["choices"][0];
    if !v["error"].is_null() || c["finish_reason"] != "stop" {
        return Err(Error::Incomplete);
    }
    let m = &c["message"];
    if !m["refusal"].is_null() {
        return Err(Error::Refused);
    }
    let text = strval(m, "content").to_owned();
    let reasoning = strval(m, "reasoning_content").to_owned();
    if text.is_empty() && reasoning.is_empty() {
        return Err(Error::Incomplete);
    }
    let mut answer = Answer {
        text,
        reasoning,
        ..Default::default()
    };
    usage(&mut answer, &v["usage"], protocol);
    Ok(answer)
}
pub struct Events {
    protocol: Protocol,
    buffer: Vec<u8>,
    scanned: usize,
    data: String,
    total: usize,
    pub done: bool,
    answer: Answer,
}
impl Events {
    pub fn new(protocol: Protocol) -> Self {
        Self {
            protocol,
            buffer: vec![],
            scanned: 0,
            data: String::new(),
            total: 0,
            done: false,
            answer: Answer::default(),
        }
    }
    pub fn push(&mut self, chunk: &[u8], emit: &mut impl FnMut(&str, &str)) -> Result<(), Error> {
        self.total = self
            .total
            .checked_add(chunk.len())
            .filter(|n| *n <= MAX_BYTES)
            .ok_or(Error::Size)?;
        self.buffer.extend_from_slice(chunk);
        let buf = std::mem::take(&mut self.buffer);
        let mut start = 0;
        for (offset, _) in buf[self.scanned..]
            .iter()
            .enumerate()
            .filter(|(_, v)| **v == b'\n')
        {
            let end = self.scanned + offset;
            let line = std::str::from_utf8(&buf[start..end])
                .map_err(|_| Error::Incomplete)?
                .trim_end_matches('\r');
            start = end + 1;
            if line.is_empty() {
                self.event(emit)?
            } else if let Some(s) = line.strip_prefix("data:") {
                if !self.data.is_empty() {
                    self.data.push('\n')
                }
                self.data.push_str(s.trim_start_matches(' '))
            }
        }
        self.buffer = buf;
        if start != 0 {
            self.buffer.drain(..start);
        }
        self.scanned = self.buffer.len();
        Ok(())
    }
    fn event(&mut self, emit: &mut impl FnMut(&str, &str)) -> Result<(), Error> {
        let data = std::mem::take(&mut self.data);
        if data.is_empty() {
            return Ok(());
        }
        if self.done {
            return if data == "[DONE]" {
                Ok(())
            } else {
                Err(Error::Incomplete)
            };
        }
        if data == "[DONE]" {
            if self.protocol == Protocol::Chat {
                self.done = true;
                return Ok(());
            }
            return Err(Error::Incomplete);
        }
        let v: Value = serde_json::from_str(&data).map_err(|_| Error::Incomplete)?;
        if !v["error"].is_null() {
            return Err(Error::Incomplete);
        }
        let (text, reason) = if self.protocol == Protocol::Chat {
            usage(&mut self.answer, &v["usage"], self.protocol);
            let c = &v["choices"][0];
            if let Some(reason) = c["finish_reason"].as_str() {
                if reason != "stop" {
                    return Err(Error::Incomplete);
                }
            }
            let d = &c["delta"];
            if !d["refusal"].is_null() {
                return Err(Error::Refused);
            }
            (
                strval(d, "content"),
                d["reasoning_content"]
                    .as_str()
                    .or_else(|| d["reasoning"].as_str())
                    .unwrap_or(""),
            )
        } else {
            match strval(&v, "type") {
                "response.output_text.delta" => (strval(&v, "delta"), ""),
                "response.reasoning_summary_text.delta" => ("", strval(&v, "delta")),
                "error" | "response.failed" | "response.cancelled" | "response.incomplete" => {
                    return Err(Error::Incomplete)
                }
                "response.refusal.delta" | "response.refusal.done" => return Err(Error::Refused),
                "response.completed" => {
                    usage(&mut self.answer, &v["response"]["usage"], self.protocol);
                    let final_text = final_response(&v["response"])?;
                    let tail = final_text
                        .strip_prefix(&self.answer.text)
                        .ok_or(Error::Incomplete)?;
                    if !tail.is_empty() {
                        emit(tail, "")
                    }
                    self.answer.text = final_text;
                    self.done = true;
                    return Ok(());
                }
                _ => return Ok(()),
            }
        };
        if !text.is_empty() || !reason.is_empty() {
            self.answer.text.push_str(text);
            self.answer.reasoning.push_str(reason);
            emit(text, reason)
        }
        Ok(())
    }
    pub fn finish(mut self, emit: &mut impl FnMut(&str, &str)) -> Result<Answer, Error> {
        // An event needs a terminating separator; a truncated JSON object or
        // dropped connection before the terminal event is never a completion.
        if !self.done && !self.data.is_empty() && self.buffer.is_empty() {
            self.event(emit)?
        }
        if !self.done || self.answer.text.is_empty() && self.answer.reasoning.is_empty() {
            Err(Error::Incomplete)
        } else {
            Ok(self.answer)
        }
    }
}
