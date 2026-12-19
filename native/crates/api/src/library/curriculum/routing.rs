use super::*;
pub(super) fn switch(c: &Connection, source: &str, target: &str, tree: &Value) -> Result<Value> {
    let preserved=c.execute("INSERT INTO question_curriculums(question_id,version_code,compulsory,chapter,knowledge)
        SELECT id,?1,category_compulsory,category_chapter,category_knowledge FROM questions
        WHERE NOT EXISTS(SELECT 1 FROM question_curriculums WHERE question_id=questions.id AND version_code=?1)",[source])?;
    let restored: i64 = c.query_row(
        "SELECT count(*) FROM question_curriculums WHERE version_code=?",
        [target],
        |r| r.get(0),
    )?;
    let mut query=c.prepare("SELECT q.question_id,coalesce(q.compulsory,''),coalesce(q.chapter,''),coalesce(q.knowledge,'')
        FROM question_curriculums q WHERE q.version_code=? AND NOT EXISTS(
            SELECT 1 FROM question_curriculums t WHERE q.question_id=t.question_id AND t.version_code=?) ORDER BY q.question_id")?;
    let missing = query
        .query_map(params![source, target], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                [r.get::<_, String>(1)?, r.get(2)?, r.get(3)?],
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut section = 0;
    let mut chapter = 0;
    if !missing.is_empty() {
        let directory = Directory::build(c, source, target, tree)?;
        let mut by_question = HashMap::<i64, Vec<String>>::new();
        let mut points = c.prepare(
            "SELECT question_id,point_code FROM question_knowledge_points WHERE role='main'",
        )?;
        let mut rows = points.query([])?;
        while let Some(r) = rows.next()? {
            by_question.entry(r.get(0)?).or_default().push(r.get(1)?);
        }
        let mut insert=c.prepare("INSERT INTO question_curriculums(question_id,version_code,compulsory,chapter,knowledge)
            VALUES (?,?,?,?,?)")?;
        for (id, source_location) in &missing {
            let p = directory.route(
                source_location,
                by_question.get(id).map_or(&[], Vec::as_slice),
            );
            if !p[2].is_empty() {
                section += 1
            } else if !p[1].is_empty() {
                chapter += 1
            }
            insert.execute(params![id, target, p[0], p[1], p[2]])?;
        }
    }
    Ok(
        json!({"source_version":source,"target_version":target,"preserved_source_mirrors":preserved,
        "restored_existing":restored,"created":missing.len(),"section":section,"chapter":chapter,
        "unclassified":missing.len()-section-chapter}),
    )
}
type Location = [String; 3];
type Locations = HashSet<Location>;
type Chapter = [String; 2];
fn chapter(loc: &Location) -> Chapter {
    [loc[0].clone(), loc[1].clone()]
}
fn only(paths: &Locations) -> Option<Location> {
    let mut result = paths.iter().next()?.clone();
    for path in paths {
        if result[..2] != path[..2] {
            return None;
        }
        if result[2] != path[2] {
            result[2].clear()
        }
    }
    Some(result)
}
#[derive(Default)]
struct Directory {
    by_code: HashMap<String, Locations>,
    by_source: HashMap<Location, Locations>,
    order: HashMap<Chapter, usize>,
    terminal: Locations,
}
impl Directory {
    fn route(&self, loc: &Location, codes: &[String]) -> Location {
        let points: Vec<_> = codes
            .iter()
            .filter_map(|k| self.by_code.get(k))
            .filter(|p| !p.is_empty())
            .collect();
        let contextual = |p: &Location| -> Location {
            only(
                &points
                    .iter()
                    .flat_map(|a| a.iter())
                    .filter(|v| v[..2] == p[..2])
                    .cloned()
                    .collect(),
            )
            .unwrap_or_default()
        };
        if let Some(latest) = points
            .iter()
            .filter_map(|p| only(p))
            .max_by_key(|p| self.order[&chapter(p)])
        {
            if points.iter().any(|p| {
                only(p).is_none()
                    && p.iter()
                        .any(|v| self.order[&chapter(v)] > self.order[&chapter(&latest)])
            }) {
                return Location::default();
            }
            return contextual(&latest);
        }
        let precise = !loc[2].is_empty() && self.by_source.contains_key(loc);
        let mut lookup = loc.clone();
        if !precise {
            lookup[2].clear()
        }
        if let Some(candidates) = self.by_source.get(&lookup) {
            if precise && candidates.is_empty() {
                return Location::default();
            }
            if let Some(mut position) = only(candidates) {
                if !points.is_empty() {
                    return contextual(&position);
                }
                if !precise {
                    position[2].clear()
                }
                return position;
            }
        }
        if !points.is_empty() {
            return Location::default();
        }
        let mut direct = loc.clone();
        if !self.order.contains_key(&chapter(loc)) {
            let mut choices = self.order.keys().filter(|k| k[1] == loc[1]);
            let Some(chosen) = choices.next() else {
                return Location::default();
            };
            if choices.next().is_some() {
                return Location::default();
            }
            direct[0] = chosen[0].clone();
        }
        if !self.terminal.contains(&direct) {
            direct[2].clear()
        }
        direct
    }
    fn build(c: &Connection, source: &str, target: &str, tree: &Value) -> Result<Self> {
        let mut index = Self::default();
        let mut ancestors = HashMap::new();
        let mut parents = HashSet::new();
        let catalog = knowledge::catalog()?;
        for a in catalog["curriculum_hierarchies"][target]
            .as_array()
            .into_iter()
            .flatten()
        {
            let book = text(a, "compulsory").to_owned();
            let title = text(a, "chapter").to_owned();
            let section = a["reference_section"]
                .as_str()
                .unwrap_or(text(a, "knowledge"))
                .to_owned();
            let lineage = a
                .get("reference_ancestors")
                .unwrap_or(&a["ancestors"])
                .as_array()
                .ok_or_else(invalid)?;
            for name in lineage.iter().filter_map(Value::as_str) {
                parents.insert([
                    book.clone(),
                    title.clone(),
                    name.split_whitespace().collect(),
                ]);
            }
            ancestors.insert([book, title, section], lineage);
        }
        for (book, chapters) in tree.as_object().ok_or_else(invalid)? {
            for (title, sections) in chapters.as_object().ok_or_else(invalid)? {
                index
                    .order
                    .insert([book.clone(), title.clone()], index.order.len());
                for section in array(sections, 10000)? {
                    let name = section.as_str().ok_or_else(invalid)?;
                    if !parents.contains(&[
                        book.clone(),
                        title.clone(),
                        name.split_whitespace().collect(),
                    ]) {
                        index
                            .terminal
                            .insert([book.clone(), title.clone(), name.to_owned()]);
                    }
                }
            }
        }
        let mut stmt = c.prepare(
            "SELECT point_code,version_code,compulsory,chapter,knowledge,reference_section,level
            FROM knowledge_point_curriculums WHERE version_code IN (?,?)",
        )?;
        let mut rows = stmt.query(params![source, target])?;
        let mut sources = vec![];
        let mut records = HashMap::<String, Vec<(Location, String, bool)>>::new();
        while let Some(row) = rows.next()? {
            let code: String = row.get(0)?;
            let loc: Location = [row.get(2)?, row.get(3)?, row.get(4)?];
            if row.get::<_, String>(1)? == source {
                sources.push((code, loc));
                continue;
            }
            if !index.order.contains_key(&chapter(&loc))
                || (!loc[2].is_empty()
                    && !tree[&loc[0]][&loc[1]]
                        .as_array()
                        .is_some_and(|v| v.iter().any(|s| s == &loc[2])))
            {
                continue;
            }
            let leaf = row.get::<_, String>(6)? == "leaf" && index.terminal.contains(&loc);
            records
                .entry(code)
                .or_default()
                .push((loc, row.get(5)?, leaf));
        }
        for (code, paths) in records {
            let locations = index.by_code.entry(code).or_default();
            for (loc, reference, leaf) in &paths {
                if *leaf {
                    locations.insert(loc.clone());
                    continue;
                }
                if !paths.iter().any(|(other, section, terminal)| {
                    *terminal
                        && other[..2] == loc[..2]
                        && (loc == other
                            || loc[2].is_empty()
                            || ancestors
                                .get(&[loc[0].clone(), loc[1].clone(), section.clone()])
                                .is_some_and(|a| a.iter().any(|v| v == reference)))
                }) {
                    locations.insert([loc[0].clone(), loc[1].clone(), String::new()]);
                }
            }
        }
        for (code, mut loc) in sources {
            let targets = index.by_code.get(&code).into_iter().flatten().cloned();
            index
                .by_source
                .entry(loc.clone())
                .or_default()
                .extend(targets.clone());
            loc[2].clear();
            index.by_source.entry(loc).or_default().extend(targets);
        }
        Ok(index)
    }
}
