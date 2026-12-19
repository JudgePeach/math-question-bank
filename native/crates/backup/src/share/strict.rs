//! Reject duplicate keys at every depth before projecting the portable schema.
use super::*;
use serde::{
    de::{Error, MapAccess, SeqAccess, Visitor},
    Deserialize, Deserializer,
};
use std::fmt;
struct Unique(Value);
struct Node;
impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        d.deserialize_any(Node)
    }
}
impl<'de> Visitor<'de> for Node {
    type Value = Unique;
    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("unique JSON fields")
    }
    fn visit_bool<E>(self, v: bool) -> std::result::Result<Unique, E> {
        Ok(Unique(v.into()))
    }
    fn visit_u64<E>(self, v: u64) -> std::result::Result<Unique, E> {
        Ok(Unique(v.into()))
    }
    fn visit_i64<E>(self, v: i64) -> std::result::Result<Unique, E> {
        Ok(Unique(v.into()))
    }
    fn visit_f64<E>(self, v: f64) -> std::result::Result<Unique, E> {
        Ok(Unique(v.into()))
    }
    fn visit_str<E>(self, v: &str) -> std::result::Result<Unique, E> {
        Ok(Unique(v.into()))
    }
    fn visit_unit<E>(self) -> std::result::Result<Unique, E> {
        Ok(Unique(Value::Null))
    }
    fn visit_map<M: MapAccess<'de>>(self, mut input: M) -> std::result::Result<Unique, M::Error> {
        let mut value = serde_json::Map::new();
        while let Some(key) = input.next_key::<String>()? {
            if value.contains_key(&key) {
                return Err(M::Error::custom("duplicate key"));
            }
            value.insert(key, input.next_value::<Unique>()?.0);
        }
        Ok(Unique(Value::Object(value)))
    }
    fn visit_seq<S: SeqAccess<'de>>(self, mut input: S) -> std::result::Result<Unique, S::Error> {
        let mut a = Vec::new();
        while let Some(v) = input.next_element::<Unique>()? {
            a.push(v.0);
        }
        Ok(Unique(Value::Array(a)))
    }
}
pub(crate) fn parse(data: &[u8]) -> Result<Value> {
    Ok(serde_json::from_slice::<Unique>(data)?.0)
}
pub(super) fn visit_records(input: impl Read, emit: impl FnMut(Value) -> Result<()>) -> Result<()> {
    struct Rows<F>(F);
    impl<'de, F: FnMut(Value) -> Result<()>> Visitor<'de> for Rows<F> {
        type Value = ();
        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("question array")
        }
        fn visit_seq<S: SeqAccess<'de>>(
            mut self,
            mut rows: S,
        ) -> std::result::Result<(), S::Error> {
            while let Some(row) = rows.next_element::<Unique>()? {
                (self.0)(row.0).map_err(S::Error::custom)?;
            }
            Ok(())
        }
    }
    let mut d = serde_json::Deserializer::from_reader(input);
    d.deserialize_seq(Rows(emit))?;
    d.end()?;
    Ok(())
}
