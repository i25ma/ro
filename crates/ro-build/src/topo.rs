//! Deterministic topological sort of the dependency graph.
//!
//! Why this lives in the **build**, not in the Core:
//! topological sorting needs a queue and an adjacency list -> memory allocation ->
//! it would break the Core's "zero allocation" constraint. The build therefore bakes the
//! topological order into `plan.bin` and the Core simply walks the array.
//!
//! Determinism: Kahn's algorithm with a **total order tie-break** on
//! `(priority, sdk_id)`. Picking "any" zero-indegree node would make the output depend
//! on container iteration order, which would break the byte-for-byte reproducibility
//! that the whole plan format is built on.

use crate::error::{BuildError, Diagnostic, ErrorCode};
use crate::ir::SdkEntryIr;
use std::collections::{BTreeSet, HashMap};

/// Sort `entries` into topological order.
///
/// * `depends_on` holds sdk **ids** (strings); the graph is built from them.
/// * dependencies are **strictly before** their dependents
/// * within the same topological layer the order is `(priority, sdk_id)` ascending
pub fn topological_sort(entries: &[SdkEntryIr], file: &str) -> Result<Vec<SdkEntryIr>, BuildError> {
    if entries.is_empty() {
        return Ok(Vec::new());
    }

    let index_of: HashMap<&str, usize> = entries
        .iter()
        .enumerate()
        .map(|(i, e)| (e.id.as_str(), i))
        .collect();

    // adjacency: dep -> dependents
    let mut dependents: Vec<Vec<usize>> = vec![Vec::new(); entries.len()];
    // indegree: number of unmet dependencies
    let mut indegree: Vec<usize> = vec![0; entries.len()];

    for (i, e) in entries.iter().enumerate() {
        for dep in &e.depends_on {
            let Some(&j) = index_of.get(dep.as_str()) else {
                // Unknown dependency is already reported as E009 during validation.
                continue;
            };
            dependents[j].push(i);
            indegree[i] += 1;
        }
    }

    // The ready set is kept sorted by (priority, sdk_id) -> deterministic output.
    let mut ready: BTreeSet<(u32, u32, usize)> = BTreeSet::new();
    for i in 0..entries.len() {
        if indegree[i] == 0 {
            ready.insert((entries[i].priority, entries[i].sdk_id, i));
        }
    }

    let mut order: Vec<usize> = Vec::with_capacity(entries.len());
    while let Some(&(_, _, i)) = ready.iter().next() {
        ready.remove(&(entries[i].priority, entries[i].sdk_id, i));
        order.push(i);
        for &d in &dependents[i] {
            indegree[d] -= 1;
            if indegree[d] == 0 {
                ready.insert((entries[d].priority, entries[d].sdk_id, d));
            }
        }
    }

    if order.len() != entries.len() {
        let remaining: Vec<usize> = (0..entries.len()).filter(|i| !order.contains(i)).collect();
        let path = find_cycle(&remaining, &dependents);
        let path_text = path
            .iter()
            .map(|i| entries[*i].id.clone())
            .collect::<Vec<_>>()
            .join(" -> ");
        return Err(BuildError::single(
            Diagnostic::new(
                ErrorCode::E006,
                "sdks",
                file,
                format!("dependency cycle detected: {path_text}"),
            )
            .with_actual(path_text.clone())
            .with_suggestion("break the cycle: one of the dependsOn declarations must go"),
        ));
    }

    Ok(order.into_iter().map(|i| entries[i].clone()).collect())
}

/// Find one concrete cycle inside the remaining (cyclic) subgraph, for diagnostics.
fn find_cycle(remaining: &[usize], dependents: &[Vec<usize>]) -> Vec<usize> {
    let in_remaining: std::collections::HashSet<usize> = remaining.iter().copied().collect();
    let mut visited: std::collections::HashSet<usize> = std::collections::HashSet::new();
    let mut stack: Vec<usize> = Vec::new();

    for &start in remaining {
        if visited.contains(&start) {
            continue;
        }
        if let Some(cycle) = dfs(start, dependents, &in_remaining, &mut visited, &mut stack) {
            return cycle;
        }
    }
    remaining.to_vec()
}

fn dfs(
    node: usize,
    dependents: &[Vec<usize>],
    in_remaining: &std::collections::HashSet<usize>,
    visited: &mut std::collections::HashSet<usize>,
    stack: &mut Vec<usize>,
) -> Option<Vec<usize>> {
    visited.insert(node);
    stack.push(node);
    for &next in &dependents[node] {
        if !in_remaining.contains(&next) {
            continue;
        }
        if let Some(pos) = stack.iter().position(|x| *x == next) {
            let mut cycle = stack[pos..].to_vec();
            cycle.push(next);
            return Some(cycle);
        }
        if !visited.contains(&next) {
            if let Some(c) = dfs(next, dependents, in_remaining, visited, stack) {
                return Some(c);
            }
        }
    }
    stack.pop();
    None
}
