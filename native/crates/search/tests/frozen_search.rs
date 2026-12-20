//! Shared SQL and expectations from the fixed historical search oracle.
//! The archived capture harness is in 9ffe3ee; Rust runs these fixtures directly.
use mathbank_search::{reader, web};
use mathbank_storage::schema::DDL;
use rusqlite::Connection;
use serde_json::{json, Value};

fn fixture() -> Connection {
    let connection = Connection::open_in_memory().unwrap();
    connection.execute_batch(DDL).unwrap();
    connection
        .execute_batch(include_str!("frozen_search_fixture.sql"))
        .unwrap();
    connection
}

#[test]
fn web_search_matches_frozen_ids_pagination_and_rejections() {
    let connection = fixture();
    let cases: Vec<Value> = serde_json::from_str(include_str!("frozen_search_cases.json")).unwrap();
    for case in cases {
        let name = case["name"].as_str().unwrap();
        let mut uri = form_urlencoded::Serializer::new(String::new());
        uri.append_pair("sort", "asc");
        if case["params"].get("page").is_none() {
            uri.append_pair("page", "1");
        }
        if let Some(tail) = case["tail"].as_str() {
            let mut query = (0..120)
                .rev()
                .map(|value| format!("term{value:04}"))
                .collect::<Vec<_>>();
            query.push(tail.into());
            uri.append_pair("q", &query.join(" "));
        }
        for (key, value) in case["params"].as_object().unwrap() {
            if let Some(values) = value.as_array() {
                for v in values {
                    match v.as_str() {
                        Some(word) => uri.append_pair(key, word),
                        None => uri.append_pair(key, &v.to_string()),
                    };
                }
            } else {
                match value.as_str() {
                    Some(word) => uri.append_pair(key, word),
                    None => uri.append_pair(key, &value.to_string()),
                };
            }
        }
        let response = web::request(
            &connection,
            &format!("/api/questions?{}", uri.finish()),
            "A",
        );
        if case["error"] == true {
            assert!(response.is_err(), "{name}: {response:?}");
            continue;
        }
        let response = response
            .unwrap_or_else(|error| panic!("{name}: {error}"))
            .unwrap();
        let ids: Vec<_> = response["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|item| item["id"].as_i64().unwrap())
            .collect();
        assert_eq!(json!(ids), case["ids"], "{name}");
        assert_eq!(response["total"], case["total"], "{name}");
    }
}

#[test]
fn pasted_query_has_one_tail_bind_and_agent_keeps_the_legacy_literal() {
    let connection = fixture();
    let terms = |len| reader::Query {
        query: (0..len)
            .map(|n| format!("Term{n:04}"))
            .collect::<Vec<_>>()
            .join(" "),
        ..Default::default()
    };
    let (long, binds) = reader::paper_filter(&connection, &terms(120)).unwrap();
    let (short, count) = reader::paper_filter(&connection, &terms(9)).unwrap();
    assert_eq!(long, short);
    assert_eq!(binds.len(), count.len());
    let rusqlite::types::Value::Text(tail) = binds.last().unwrap() else {
        panic!()
    };
    assert_eq!(
        serde_json::from_str::<Vec<String>>(tail).unwrap().len(),
        112
    );
    assert_eq!(long.matches("json_each(?)").count(), 1);
    let query = reader::Query {
        query: "通项 等比".into(),
        ..Default::default()
    };
    assert_eq!(reader::list(&connection, &query).unwrap().total, 2);
    assert_eq!(
        reader::agent_search(&connection, &query, "candidate", false, false).unwrap()["total"],
        0
    );
}
