//! Deterministic, text-only subset of v1 planar constructions. No TeX from
//! the plan is interpreted or copied; only checked finite coordinates,
//! whitelisted labels and primitives are serialized.
use serde::Deserialize;
use serde_json::Value;
use std::{collections::BTreeMap, fmt::Write};
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    mathbank_geometry: u8,
    axes: bool,
    points: Vec<Vec<Value>>,
    draw: Vec<Vec<Value>>,
    checks: Vec<Vec<Value>>,
}
#[derive(Copy, Clone)]
struct P(f64, f64);
impl P {
    fn add(self, b: P) -> P {
        P(self.0 + b.0, self.1 + b.1)
    }
    fn sub(self, b: P) -> P {
        P(self.0 - b.0, self.1 - b.1)
    }
    fn times(self, k: f64) -> P {
        P(self.0 * k, self.1 * k)
    }
    fn dot(self, b: P) -> f64 {
        self.0 * b.0 + self.1 * b.1
    }
    fn cross(self, b: P) -> f64 {
        self.0 * b.1 - self.1 * b.0
    }
    fn norm(self) -> f64 {
        self.0.hypot(self.1)
    }
    fn unit(self) -> Option<P> {
        let n = self.norm();
        (n > 1e-6).then(|| self.times(1. / n))
    }
    fn perp(self) -> P {
        P(-self.1, self.0)
    }
    fn bounded(self) -> bool {
        self.0.abs() <= 10000. && self.1.abs() <= 10000.
    }
}
fn number(v: &Value) -> Option<f64> {
    v.as_f64().filter(|v| v.abs() <= 10000.)
}
fn near(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-6 * a.abs().max(b.abs()).max(1.)
}
fn side(v: &Value) -> Option<f64> {
    match v.as_str()? {
        "left" => Some(1.),
        "right" => Some(-1.),
        _ => None,
    }
}
fn id(s: &str) -> bool {
    s.len() <= 8
        && s.as_bytes().first().is_some_and(u8::is_ascii_alphabetic)
        && s.bytes().all(|c| c.is_ascii_alphanumeric())
}
fn angle(a: P, b: P, c: P) -> Option<f64> {
    let u = a.sub(b).unit()?;
    let v = c.sub(b).unit()?;
    Some(u.cross(v).abs().atan2(u.dot(v)).to_degrees())
}
fn planar(raw: &str, context: &str, instruction: &str, has_image: bool) -> Option<String> {
    if raw.chars().count() > 24000
        || has_image
        || context.contains("外接圆")
        || instruction.contains("外接圆")
    {
        return None;
    }
    let plan: Plan = serde_json::from_str(raw).ok()?;
    if plan.mathbank_geometry != 1
        || !(2..=24).contains(&plan.points.len())
        || !(1..=48).contains(&plan.draw.len())
        || !(1..=32).contains(&plan.checks.len())
    {
        return None;
    }
    let mut points: BTreeMap<&str, P> = BTreeMap::new();
    let mut labels = vec![];
    for r in &plan.points {
        let [name, label, op, args @ ..] = r.as_slice() else {
            return None;
        };
        let (n, position) = (name.as_str()?, label.as_str()?);
        if !id(n)
            || points.contains_key(n)
            || !matches!(
                position,
                "above"
                    | "below"
                    | "left"
                    | "right"
                    | "above left"
                    | "above right"
                    | "below left"
                    | "below right"
            )
        {
            return None;
        }
        let pt = |v: &Value| points.get(v.as_str()?).copied();
        let out = match (op.as_str()?, args) {
            ("xy", [x, y]) => P(number(x)?, number(y)?),
            ("midpoint", [a, b]) => {
                let (u, v) = (pt(a)?, pt(b)?);
                u.sub(v).unit()?;
                u.add(v).times(0.5)
            }
            (mode @ ("foot" | "reflect"), [p, a, b]) => {
                let (p, u, v) = (pt(p)?, pt(a)?, pt(b)?);
                let d = v.sub(u).unit()?;
                let f = u.add(d.times(p.sub(u).dot(d)));
                if mode == "foot" {
                    f
                } else {
                    f.times(2.).sub(p)
                }
            }
            ("intersection", [a, b, c, d]) => {
                let (a, b, c, d) = (pt(a)?, pt(b)?, pt(c)?, pt(d)?);
                let (u, v) = (b.sub(a).unit()?, d.sub(c).unit()?);
                let den = u.cross(v);
                if den.abs() <= 1e-6 {
                    return None;
                }
                a.add(u.times(c.sub(a).cross(v) / den))
            }
            ("isosceles_apex", [a, b, t, s]) => {
                let (a, b, t) = (pt(a)?, pt(b)?, number(t)?);
                if t <= 0. || t >= 180. {
                    return None;
                }
                let u = b.sub(a).unit()?;
                a.add(b).times(0.5).add(
                    u.perp()
                        .times(b.sub(a).norm() * 0.5 / (t.to_radians() * 0.5).tan() * side(s)?),
                )
            }
            ("sss", [a, b, l, r, s]) => {
                let (a, b, l, r) = (pt(a)?, pt(b)?, number(l)?, number(r)?);
                let dist = b.sub(a).norm();
                if l <= 0. || r <= 0. || dist <= (l - r).abs() + 1e-6 || dist >= l + r - 1e-6 {
                    return None;
                }
                let x = (l * l - r * r + dist * dist) / (2. * dist);
                let u = b.sub(a).unit()?;
                a.add(u.times(x))
                    .add(u.perp().times((l * l - x * x).max(0.).sqrt() * side(s)?))
            }
            _ => return None,
        };
        if !out.bounded() {
            return None;
        }
        points.insert(n, out);
        labels.push((n, position));
    }
    let pt = |v: &Value| points.get(v.as_str()?).copied();
    let mut lines = vec![];
    let mut segments = vec![];
    for r in &plan.draw {
        let [op, args @ ..] = r.as_slice() else {
            return None;
        };
        match (op.as_str()?, args) {
            ("segment", [a, b]) | ("segment", [a, b, _]) => {
                let style = if args.len() == 3 {
                    if args[2] != "dashed" {
                        return None;
                    }
                    "[dashed]"
                } else {
                    ""
                };
                pt(a)?.sub(pt(b)?).unit()?;
                let (a, b) = (a.as_str()?, b.as_str()?);
                segments.push((a, b));
                lines.push(format!(r"\draw{style} ({a}) -- ({b});"))
            }
            (kind @ ("angle" | "right_angle"), [a, b, c]) => {
                let (p, q, r) = (pt(a)?, pt(b)?, pt(c)?);
                let degrees = angle(p, q, r)?;
                let sign = p.sub(q).unit()?.cross(r.sub(q).unit()?);
                if sign.abs() <= 1e-6 {
                    return None;
                }
                let (mut a, b, mut c) = (a.as_str()?, b.as_str()?, c.as_str()?);
                if sign < 0. {
                    std::mem::swap(&mut a, &mut c)
                }
                if kind == "right_angle" {
                    if !near(degrees, 90.) {
                        return None;
                    }
                    lines.push(format!(
                        r"\pic[draw,angle radius=6pt] {{right angle={a}--{b}--{c}}};"
                    ))
                } else {
                    lines.push(format!(r#"\pic[draw,angle radius=14pt,"${degrees:.3}^\circ$"] {{angle={a}--{b}--{c}}};"#))
                }
            }
            _ => return None,
        }
    }
    for r in &plan.checks {
        let [op, args @ .., e] = r.as_slice() else {
            return None;
        };
        let e = e.as_str()?.trim();
        if e.is_empty()
            || e.chars().count() > 160
            || (!context.contains(e) && !instruction.contains(e))
        {
            return None;
        }
        let onseg = |p: P, a: P, b: P| -> Option<bool> {
            let u = b.sub(a).unit()?;
            let delta = p.sub(a);
            let v = u.dot(delta);
            Some(
                u.cross(delta).abs() <= 1e-6 * delta.norm().max(1.)
                    && v >= -1e-6
                    && v <= b.sub(a).norm() + 1e-6,
            )
        };
        let drawn = |a: &Value, b: &Value| {
            segments
                .iter()
                .any(|(x, y)| (a == *x && b == *y) || (a == *y && b == *x))
        };
        if !match (op.as_str()?, args) {
            ("distance", [a, b, d]) => {
                number(d)? >= 1e-6 && near(pt(a)?.sub(pt(b)?).norm(), number(d)?)
            }
            ("equal_length", [a, b, c, d]) => {
                let x = pt(a)?.sub(pt(b)?).norm();
                let y = pt(c)?.sub(pt(d)?).norm();
                x.min(y) > 1e-6 && near(x, y)
            }
            ("angle", [a, b, c, v]) => near(angle(pt(a)?, pt(b)?, pt(c)?)?, number(v)?),
            ("drawn_segment", [a, b]) => drawn(a, b),
            ("on_drawn_segment", [p, a, b]) => drawn(a, b) && onseg(pt(p)?, pt(a)?, pt(b)?)?,
            ("on_segment", [p, a, b]) => onseg(pt(p)?, pt(a)?, pt(b)?)?,
            ("on_line", [p, a, b]) => {
                let d = pt(p)?.sub(pt(a)?);
                pt(b)?.sub(pt(a)?).unit()?.cross(d).abs() <= 1e-6 * d.norm().max(1.)
            }
            ("midpoint", [p, a, b]) => {
                let a = pt(a)?;
                let b = pt(b)?;
                a.sub(b).unit()?;
                near(pt(p)?.sub(a.add(b).times(0.5)).norm(), 0.)
            }
            (kind @ ("parallel" | "perpendicular"), [a, b, c, d]) => {
                let u = pt(b)?.sub(pt(a)?).unit()?;
                let v = pt(d)?.sub(pt(c)?).unit()?;
                if kind == "parallel" {
                    u.cross(v).abs() <= 1e-6
                } else {
                    u.dot(v).abs() <= 1e-6
                }
            }
            ("x_less", [a, b]) => pt(b)?.0 - pt(a)?.0 > 1e-6,
            ("y_less", [a, b]) => pt(b)?.1 - pt(a)?.1 > 1e-6,
            _ => false,
        } {
            return None;
        }
    }
    let mut bounds: Vec<_> = points.values().copied().collect();
    if plan.axes {
        bounds.push(P(0., 0.))
    }
    let (mut low, mut high) = (bounds[0], bounds[0]);
    for p in bounds {
        low = P(low.0.min(p.0), low.1.min(p.1));
        high = P(high.0.max(p.0), high.1.max(p.1))
    }
    let span = (high.0 - low.0).max(high.1 - low.1);
    if span <= 1e-6
        || points.iter().any(|(n, p)| {
            points
                .iter()
                .any(|(m, q)| n != m && p.sub(*q).norm() <= 1e-6 * span)
        })
    {
        return None;
    }
    let origin = if plan.axes { P(0., 0.) } else { low };
    let xy = |p: P| {
        let p = p.sub(origin).times(6.5 / span);
        format!("({:.9},{:.9})", p.0, p.1)
    };
    let mut out = String::from("\\begin{tikzpicture}[line width=.6pt]\n");
    for &(n, _) in &labels {
        writeln!(&mut out, r"\coordinate ({n}) at {};", xy(points[n])).ok()?
    }
    if plan.axes {
        let pad = span / 10.;
        writeln!(
            &mut out,
            r"\draw[->] {} -- {} node[right] {{$x$}};",
            xy(P(low.0 - pad, 0.)),
            xy(P(high.0 + pad, 0.))
        )
        .ok()?;
        writeln!(
            &mut out,
            r"\draw[->] {} -- {} node[above] {{$y$}};",
            xy(P(0., low.1 - pad)),
            xy(P(0., high.1 + pad))
        )
        .ok()?
    }
    for l in lines {
        writeln!(&mut out, "{l}").ok()?
    }
    for (n, pos) in labels {
        let idx = n.bytes().position(|b| b.is_ascii_digit());
        let title = match idx {
            Some(i) if n[i..].bytes().all(|v| v.is_ascii_digit()) => {
                format!("{}_{{{}}}", &n[..i], &n[i..])
            }
            _ => n.into(),
        };
        writeln!(
            &mut out,
            r"\fill ({n}) circle[radius=1pt] node[{pos}=2pt] {{${title}$}};"
        )
        .ok()?
    }
    out += r"\end{tikzpicture}";
    Some(out)
}
pub fn render(raw: &str, context: &str, instruction: &str, has_image: bool) -> Option<String> {
    let raw = raw.trim();
    let raw = if raw.starts_with("```json") {
        raw.strip_prefix("```json")?.strip_suffix("```")?.trim()
    } else {
        raw
    };
    planar(raw, context, instruction, has_image)
}
