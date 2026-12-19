//! Old `/api/ai/solve` envelope over P7's single-attempt transport.
//! Desktop adapters can poll the existing request-ID events; HTTP subscribes
//! directly after preflight, without a second request to the provider.
use super::*;

impl Library {
    pub(in crate::library) fn p7_solve_compat(
        &self,
        form: Value,
        files: Vec<(String, String, Vec<u8>)>,
    ) -> Result<transport::Response> {
        self.p7_solve_compat_with(form, files, None)
    }

    pub(in crate::library) fn p7_solve_compat_with(
        &self,
        mut form: Value,
        files: Vec<(String, String, Vec<u8>)>,
        sink: Option<SolveSink<'_>>,
    ) -> Result<transport::Response> {
        if !files.is_empty() {
            return Err(invalid());
        }
        // The legacy FastAPI Form field is required and treats an empty field as absent.
        if form["content"].as_str().is_none_or(str::is_empty) {
            return Err(Problem(
                422,
                Box::new(json!({"detail":[{"type":"missing",
                "loc":["body","content"],"msg":"Field required","input":null}]})),
            ));
        }
        if !form.is_object() {
            return Err(invalid());
        }
        let streaming = form["stream"].as_str() == Some("true");
        form["stream"] = json!(streaming);
        let reply = self.p7_request_with("POST", "/api/ai/solve", form, files, sink);
        match reply {
            Ok(response) if streaming => {
                // The last buffered delta (used only when live events weren't delivered)
                // has the old data-only SSE schema. No task metadata inside the wire events.
                let body = String::from_utf8(response.body).map_err(|_| invalid())?;
                let mut normalized = String::new();
                for line in body.lines().filter_map(|line| line.strip_prefix("data: ")) {
                    let mut event: Value = serde_json::from_str(line).map_err(|_| invalid())?;
                    match event["status"].as_str() {
                        Some("done") => event = json!({"status":"done"}),
                        Some("error") => event = old_solve_error(&event),
                        Some("processing") => (),
                        _ => return Err(invalid()),
                    }
                    normalized += &format!("data: {event}\n\n");
                }
                Ok(transport::Response {
                    body: normalized.into_bytes(),
                    ..response
                })
            }
            Ok(response) => {
                let data: Value = serde_json::from_slice(&response.body).map_err(|_| invalid())?;
                Ok(transport::Response::json(
                    response.status,
                    json!({"status":"success","solution":data["solution"]}),
                ))
            }
            Err(Problem(status, data)) if data["status"] == "error" => {
                // Preserve the old outward status for upstream failures without
                // exposing upstream bodies or allowing automatic resends.
                let status = if matches!(status, 502 | 504) {
                    500
                } else {
                    status
                };
                Err(Problem(status, Box::new(old_solve_error(&data))))
            }
            Err(problem) => Err(problem),
        }
    }
}

fn old_solve_error(value: &Value) -> Value {
    json!({"status":"error","message":value["message"]})
}
