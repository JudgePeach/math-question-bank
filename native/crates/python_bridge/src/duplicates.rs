use mathbank_search::{compare, fingerprint, rank, scan, Fingerprint, Input, FINGERPRINT_VERSION};
use pyo3::{exceptions::PyValueError, prelude::*};
use std::collections::HashMap;

fn invalid(_: serde_json::Error) -> PyErr {
    PyValueError::new_err("invalid duplicate payload")
}

#[pyfunction]
fn fingerprints(py: Python<'_>, payload: &str) -> PyResult<String> {
    py.detach(|| {
        let sources: Vec<Input> = serde_json::from_str(payload).map_err(invalid)?;
        let results: Vec<_> = sources.iter().map(fingerprint).collect();
        serde_json::to_string(&results).map_err(invalid)
    })
}

#[pyfunction]
fn comparison(py: Python<'_>, payload: &str) -> PyResult<String> {
    py.detach(|| {
        let (a, b): (Fingerprint, Fingerprint) = serde_json::from_str(payload).map_err(invalid)?;
        serde_json::to_string(&compare(&a, &b)).map_err(invalid)
    })
}

#[pyfunction]
fn ranking(py: Python<'_>, payload: &str, limit: usize) -> PyResult<String> {
    py.detach(|| {
        let (q, items): (Fingerprint, Vec<Fingerprint>) =
            serde_json::from_str(payload).map_err(invalid)?;
        serde_json::to_string(&rank(&q, &items, limit)).map_err(invalid)
    })
}

#[pyfunction]
fn batch(py: Python<'_>, payload: &str, maximum: usize, cap: usize) -> PyResult<String> {
    py.detach(|| {
        let items: Vec<Fingerprint> = serde_json::from_str(payload).map_err(invalid)?;
        let result = scan(&items, maximum, cap).map_err(PyValueError::new_err)?;
        serde_json::to_string(&result).map_err(invalid)
    })
}

#[pyfunction]
fn simhash(py: Python<'_>, weights: HashMap<String, u64>) -> u128 {
    py.detach(|| mathbank_search::simhash(&weights))
}

#[pyfunction]
fn fragments(text: &str) -> Vec<String> {
    mathbank_search::text_bands(text).to_vec()
}

#[pyfunction]
fn pixels(py: Python<'_>, width: u32, height: u32, rgba: &[u8]) -> PyResult<String> {
    py.detach(|| mathbank_assets::pixel_signature(width, height, rgba))
        .ok_or_else(|| PyValueError::new_err("invalid RGBA dimensions"))
}

#[pymodule]
fn _mathbank_v3(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("FINGERPRINT_VERSION", FINGERPRINT_VERSION)?;
    m.add_function(wrap_pyfunction!(fingerprints, m)?)?;
    m.add_function(wrap_pyfunction!(comparison, m)?)?;
    m.add_function(wrap_pyfunction!(ranking, m)?)?;
    m.add_function(wrap_pyfunction!(batch, m)?)?;
    m.add_function(wrap_pyfunction!(simhash, m)?)?;
    m.add_function(wrap_pyfunction!(fragments, m)?)?;
    m.add_function(wrap_pyfunction!(pixels, m)?)?;
    Ok(())
}
