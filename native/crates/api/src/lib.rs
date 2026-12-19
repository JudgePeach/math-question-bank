use mathbank_core::{config::Settings, Error};
use serde::Serialize;
use std::net::IpAddr;
mod agent_http;
pub mod library;
pub mod native_runtime;
mod p9;
pub mod web_server;

#[derive(Serialize, Debug, Eq, PartialEq)]
pub struct Listener {
    pub host: String,
    pub port: u16,
}

impl Listener {
    pub fn resolve(settings: &Settings, web_enabled: bool) -> Result<Option<Self>, Error> {
        if !web_enabled {
            return Ok(None);
        }
        let host = match settings.get("MATHBANK_HOST").map(|s| s.trim()) {
            None => "127.0.0.1".to_owned(),
            Some("localhost") => "localhost".to_owned(),
            Some(value) => value
                .parse::<IpAddr>()
                .map_err(|_| Error::Host)?
                .to_string(),
        };
        let port = match settings.get("MATHBANK_PORT") {
            None => 8000,
            Some(raw) if raw.len() <= 5 && raw.bytes().all(|b| b.is_ascii_digit()) => raw
                .parse::<u16>()
                .ok()
                .filter(|p| *p != 0)
                .ok_or(Error::Port)?,
            _ => return Err(Error::Port),
        };
        Ok(Some(Self { host, port }))
    }
}
