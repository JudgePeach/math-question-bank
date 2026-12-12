use crate::{compare, Comparison, Fingerprint, Level};
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet, HashMap};

type Pair = (usize, usize);

#[derive(Serialize, Debug)]
pub struct Evidence {
    pub left_index: usize,
    pub right_index: usize,
    pub comparison: Comparison,
}

#[derive(Serialize, Debug)]
pub struct Group {
    pub member_indexes: BTreeSet<usize>,
    pub strongest_classification: Level,
    pub comparisons: Vec<Evidence>,
}

#[derive(Serialize, Default, Debug)]
pub struct Scan {
    pub groups: Vec<Group>,
    pub candidate_pair_count: usize,
    pub compared_pair_count: usize,
    pub exact_group_count: usize,
    pub truncated_bucket_count: usize,
    pub dropped_candidate_pair_count: usize,
}

struct Candidates<'a> {
    inputs: &'a [Fingerprint],
    max_bucket: usize,
    counts: Vec<usize>,
    accepted: BTreeSet<Pair>,
    rejected: BTreeSet<Pair>,
    truncated: usize,
}

impl Candidates<'_> {
    fn accept(&mut self, i: usize, j: usize) {
        self.accepted.insert((i, j));
        self.counts[i] += 1;
        self.counts[j] += 1;
    }

    fn buckets(
        &mut self,
        buckets: impl Iterator<Item = Vec<usize>>,
        limit: usize,
        eligible: &[bool],
    ) {
        for members in buckets {
            if members.len() < 2 || !members.iter().any(|i| eligible[*i]) {
                continue;
            }
            if members.len() > self.max_bucket {
                self.truncated += 1;
                continue;
            }
            for (offset, &i) in members.iter().enumerate() {
                for &j in &members[offset + 1..] {
                    if !(eligible[i] || eligible[j])
                        || self.inputs[i].exact_hash == self.inputs[j].exact_hash
                        || self.accepted.contains(&(i, j))
                    {
                        continue;
                    }
                    if self.counts[i] >= limit || self.counts[j] >= limit {
                        self.rejected.insert((i, j));
                    } else {
                        self.accept(i, j);
                    }
                }
            }
        }
    }

    fn evidence(&self, &(i, j): &Pair) -> Option<Evidence> {
        let comparison = compare(&self.inputs[i], &self.inputs[j]);
        (comparison.classification != Level::None).then_some(Evidence {
            left_index: i,
            right_index: j,
            comparison,
        })
    }
}

fn root(parent: &mut [usize], mut i: usize) -> usize {
    while parent[i] != i {
        parent[i] = parent[parent[i]];
        i = parent[i];
    }
    i
}

fn group(n: usize, comparisons: Vec<Evidence>) -> Vec<Group> {
    let mut parent: Vec<_> = (0..n).collect();
    for e in &comparisons {
        let i = root(&mut parent, e.left_index);
        let j = root(&mut parent, e.right_index);
        parent[i.max(j)] = i.min(j);
    }
    let mut groups = BTreeMap::new();
    for e in comparisons {
        let g = groups
            .entry(root(&mut parent, e.left_index))
            .or_insert_with(|| Group {
                member_indexes: BTreeSet::new(),
                strongest_classification: Level::None,
                comparisons: vec![],
            });
        g.member_indexes.extend([e.left_index, e.right_index]);
        g.strongest_classification = g.strongest_classification.max(e.comparison.classification);
        g.comparisons.push(e);
    }
    groups.into_values().collect()
}

pub fn scan(inputs: &[Fingerprint], max_bucket: usize, cap: usize) -> Result<Scan, &'static str> {
    if max_bucket < 2 || cap == 0 {
        return Err("invalid batch limits");
    }
    let n = inputs.len();
    let mut c = Candidates {
        inputs,
        max_bucket,
        counts: vec![0; n],
        accepted: Default::default(),
        rejected: Default::default(),
        truncated: 0,
    };
    let mut exact = HashMap::<&str, Vec<usize>>::new();
    let mut sim = BTreeMap::<_, Vec<usize>>::new();
    for (idx, item) in inputs.iter().enumerate() {
        exact.entry(&item.exact_hash).or_default().push(idx);
        for key in item.bands.iter().enumerate() {
            sim.entry(key).or_default().push(idx);
        }
    }
    let mut exact_group_count = 0;
    for members in exact.values().filter(|g| g.len() > 1) {
        exact_group_count += 1;
        for pair in members.windows(2) {
            c.accept(pair[0], pair[1]);
        }
    }
    let mut eligible = vec![true; n];
    c.buckets(sim.into_values(), cap.div_ceil(2), &eligible);
    let primary = c.accepted.clone();
    let mut comparisons: Vec<_> = primary.iter().filter_map(|p| c.evidence(p)).collect();
    for e in &comparisons {
        eligible[e.left_index] = false;
        eligible[e.right_index] = false;
    }
    if eligible.contains(&true) {
        let mut text = BTreeMap::<_, Vec<usize>>::new();
        for (idx, item) in inputs.iter().enumerate() {
            for key in item.text_bands.iter().enumerate() {
                if key.1 != "ffffffffffffffff" {
                    text.entry(key).or_default().push(idx);
                }
            }
        }
        c.buckets(text.into_values(), cap, &eligible);
        comparisons.extend(
            c.accepted
                .difference(&primary)
                .filter_map(|p| c.evidence(p)),
        );
    }
    Ok(Scan {
        groups: group(n, comparisons),
        candidate_pair_count: c.accepted.len(),
        compared_pair_count: c.accepted.len(),
        exact_group_count,
        truncated_bucket_count: c.truncated,
        dropped_candidate_pair_count: c.rejected.difference(&c.accepted).count(),
    })
}
