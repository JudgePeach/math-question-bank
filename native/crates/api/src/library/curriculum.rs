use super::*;
use std::{io::Write, path::Path};
mod routing;
pub(super) fn save(service: &Library, old: &Value, v: &Value) -> Result<Value> {
    if !v["question_types"].is_array()
        || !v["difficulties"].is_array()
        || !v["curriculum"].is_object()
    {
        return Err(invalid());
    }
    let source = text(old, "curriculum_version");
    let target = v["curriculum_version"]
        .as_str()
        .unwrap_or(source)
        .trim()
        .to_uppercase();
    if !matches!(target.as_str(), "A" | "B" | "S" | "H" | "N" | "X") {
        return Err(invalid());
    }
    let mut data = v.clone();
    data["curriculum_version"] = target.clone().into();
    let journal = service.project.state().join("curriculum-pending.json");
    let summary=service.writer.write::<_,Problem>(|c|{
        let before=fingerprint(c)?;
        let summary=if source!=target{routing::switch(c,source,&target,&data["curriculum"])?}else{Value::Null};
        c.execute("UPDATE questions SET (category_compulsory,category_chapter,category_knowledge)=
            (SELECT compulsory,chapter,knowledge FROM question_curriculums WHERE question_id=questions.id AND version_code=?1)
            WHERE EXISTS(SELECT 1 FROM question_curriculums WHERE question_id=questions.id AND version_code=?1)",[&target])?;
        let after=fingerprint(c)?;
        write(&journal,&json!({"before":before,"after":after,"metadata":data}))?;
        Ok(summary)
    })?;
    let mut reply = json!({"status":"success","message":"元数据配置保存成功！","curriculum_version":target,"classification_switch":summary});
    if write(&service.project.custom_metadata(), &data).is_err()
        || fs::remove_file(journal).is_err()
    {
        reply["warning"] = "分类已提交，教材配置将在下次打开时恢复。".into();
    }
    Ok(reply)
}

pub(super) fn preset(version: &str) -> Result<Value> {
    let code = version.trim().to_uppercase();
    let title = match code.as_str() {
        "A" => "人教A版",
        "B" => "人教B版",
        "S" => "苏教版",
        "H" => "沪教版",
        "N" => "北师大版",
        "X" => "湘教版",
        _ => return Err(invalid()),
    };
    Ok(
        json!({"version":code,"name":title,"metadata":{"curriculum_version":code,
        "curriculum":knowledge::tree(&code)?,"question_types":[
            {"value":"single_choice","label":"单选题"},{"value":"multi_choice","label":"多选题"},
            {"value":"fill_in_blank","label":"填空题"},{"value":"detailed_answer","label":"解答题"}],
        "difficulties":[
            {"value":"easy_error","label":"易错题","color":"text-green-600 bg-green-50 border-green-200"},
            {"value":"normal","label":"常规题","color":"text-blue-600 bg-blue-50 border-blue-200"},
            {"value":"challenge","label":"挑战题","color":"text-red-600 bg-red-50 border-red-200"},
            {"value":"qiangji","label":"强基题","color":"text-purple-600 bg-purple-50 border-purple-200"}]}}),
    )
}
fn failure() -> Problem {
    error(503, "教材配置未同步，请检查存储空间并重新打开试用库")
}
fn write(path: &Path, data: &Value) -> Result<()> {
    let parent = path.parent().ok_or_else(failure)?;
    fs::create_dir_all(parent).map_err(|_| failure())?;
    if fs::symlink_metadata(parent).is_ok_and(|m| !m.is_dir() || m.is_symlink()) {
        return Err(failure());
    }
    let mut temp = tempfile::NamedTempFile::new_in(parent).map_err(|_| failure())?;
    temp.write_all(data.to_string().as_bytes())
        .map_err(|_| failure())?;
    temp.as_file().sync_all().map_err(|_| failure())?;
    temp.persist(path).map_err(|_| failure())?;
    Ok(())
}
fn fingerprint(c: &Connection) -> Result<String> {
    let mut digest = Sha256::new();
    for sql in ["SELECT json_array(id,category_compulsory,category_chapter,category_knowledge) FROM questions ORDER BY id",
        "SELECT json_array(question_id,version_code,compulsory,chapter,knowledge) FROM question_curriculums ORDER BY id"]{
        let mut stmt=c.prepare(sql)?;
        let mut rows=stmt.query([])?;
        while let Some(r)=rows.next()?{digest.update(r.get_ref(0)?.as_bytes().map_err(|_|invalid())?);}
        digest.update(b"\n");
    }
    Ok(format!("{:x}", digest.finalize()))
}
pub(super) fn recover(c: &Connection, p: &Project) -> Result<()> {
    let journal = p.state().join("curriculum-pending.json");
    if !journal.try_exists().map_err(|_| failure())? {
        return Ok(());
    }
    let pending: Value = serde_json::from_slice(&fs::read(&journal).map_err(|_| failure())?)
        .map_err(|_| failure())?;
    let actual = fingerprint(c)?;
    if pending["after"] == actual && pending["metadata"].is_object() {
        write(&p.custom_metadata(), &pending["metadata"])?;
    } else if pending["before"] != actual {
        return Err(failure());
    }
    fs::remove_file(journal).map_err(|_| failure())?;
    Ok(())
}
