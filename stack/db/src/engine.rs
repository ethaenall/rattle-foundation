// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Running a statement on the tables in memory. Pure.
//!
//! A statement is all or nothing: it works on a copy of the one table it
//! changes and puts the copy in only when every row succeeded, so a
//! failed INSERT of many rows, or an UPDATE that breaks a key half way,
//! leaves the table as it was.
//!
//! NULL is unknown, as in SQL: a comparison with NULL is unknown, and
//! WHERE keeps a row only when its condition is true. Arithmetic that
//! overflows, or divides by zero, is an error, never a wrong number.
//!
//! A SELECT with GROUP BY or an aggregate returns one row per group: the
//! aggregates fold the group's rows as they are read (see `aggregate`),
//! `count(*)` counts the rows of a group, `count(expr)` counts the rows
//! where `expr` is not NULL, and HAVING keeps the groups whose condition
//! is true.
//!
//! `JOIN ... ON` builds one table from several before any of that (see
//! `join`).

use std::collections::{BTreeMap, BTreeSet};

use crate::aggregate;
use crate::join::{self, Exprs};
use crate::parse::{ColumnDef, Expr, Op, Pick, Statement};
use crate::value::Value;

/// The most rows one table may hold.
pub const MAX_ROWS: usize = 10_000_000;

/// One table.
#[derive(Clone, Debug, PartialEq)]
pub struct Table {
    pub columns: Vec<ColumnDef>,
    pub rows: Vec<Vec<Value>>,
}

impl Table {
    fn column(&self, name: &str) -> Result<usize, String> {
        self.columns.iter().position(|c| c.name == name).ok_or_else(|| format!("no column {name}"))
    }

    /// Whether the columns make a table and every row fits them: the type,
    /// NOT NULL, and a primary key that no two rows share.
    pub fn check(&self) -> Result<(), String> {
        check_columns(&self.columns)?;
        let mut keys: Vec<BTreeSet<&Value>> = vec![BTreeSet::new(); self.columns.len()];
        for row in &self.rows {
            if row.len() != self.columns.len() {
                return Err("a row has the wrong number of values".into());
            }
            for (i, (value, column)) in row.iter().zip(&self.columns).enumerate() {
                if !value.fits(column.ty) {
                    return Err(format!("column {}: {} does not fit {:?}", column.name, shown(value), column.ty));
                }
                if column.not_null && *value == Value::Null {
                    return Err(format!("column {} may not be NULL", column.name));
                }
                if column.primary_key && !keys[i].insert(value) {
                    return Err(format!("column {}: {} is there already", column.name, shown(value)));
                }
            }
        }
        Ok(())
    }
}

/// Whether `columns` can be a table's: no name twice, and one primary key at most, which is never NULL.
fn check_columns(columns: &[ColumnDef]) -> Result<(), String> {
    let mut seen = BTreeSet::new();
    for column in columns {
        if !seen.insert(&column.name) {
            return Err(format!("column {} is named twice", column.name));
        }
        if column.primary_key && !column.not_null {
            return Err(format!("the primary key {} may not be NULL, and its column says otherwise", column.name));
        }
    }
    if columns.iter().filter(|c| c.primary_key).count() > 1 {
        return Err("a table has one primary key column at most".into());
    }
    Ok(())
}

fn shown(value: &Value) -> String {
    match value {
        Value::Null => "NULL".into(),
        Value::Int(n) => n.to_string(),
        Value::Text(t) => format!("'{}'", t.replace('\'', "''")),
    }
}

/// The tables by name.
pub type Tables = BTreeMap<String, Table>;

/// What a statement gives back.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Output {
    /// The names of the columns a SELECT returns.
    pub columns: Vec<String>,
    pub rows: Vec<Vec<Value>>,
    /// How many rows an INSERT, UPDATE or DELETE changed.
    pub changed: usize,
}

/// Where a column is read from while an expression is evaluated: no row
/// (VALUES, LIMIT, OFFSET), one row, or every row of a group.
#[derive(Clone, Copy)]
enum Scope<'a> {
    None,
    Row(&'a [Value]),
    Group(&'a [&'a [Value]]),
}

/// The value of `expr` in `scope`; `Scope::None` where no row is in scope
/// (VALUES, LIMIT, OFFSET), where naming a column is an error.
fn eval(expr: &Expr, table: &Table, scope: Scope, params: &[Value]) -> Result<Value, String> {
    Ok(match expr {
        Expr::Value(v) => v.clone(),
        Expr::Param(i) => params.get(*i).cloned().ok_or("a parameter is missing")?,
        Expr::Column(name) => match scope {
            Scope::Row(row) => row[table.column(name)?].clone(),
            Scope::Group(rows) => match rows.first() {
                Some(row) => row[table.column(name)?].clone(),
                None => return Err(format!("{name}: no column can be named in an empty group")),
            },
            Scope::None => return Err(format!("{name}: no column can be named here")),
        },
        Expr::Agg(agg, inner) => match scope {
            Scope::Group(rows) => {
                aggregate::fold(*agg, rows.iter().copied().map(|row| eval(inner, table, Scope::Row(row), params)))?
            }
            _ => return Err("an aggregate needs a group".into()),
        },
        Expr::Count(inner) => match scope {
            Scope::Group(rows) => match inner {
                None => Value::Int(rows.len() as i64),
                Some(inner) => {
                    let mut n: i64 = 0;
                    for row in rows {
                        if eval(inner, table, Scope::Row(row), params)? != Value::Null {
                            n += 1;
                        }
                    }
                    Value::Int(n)
                }
            },
            _ => return Err("an aggregate needs a group".into()),
        },
        Expr::Not(inner) => Value::of_truth(eval(inner, table, scope, params)?.truth()?.map(|b| !b)),
        Expr::Neg(inner) => match eval(inner, table, scope, params)? {
            Value::Null => Value::Null,
            Value::Int(n) => Value::Int(n.checked_neg().ok_or("an integer overflowed")?),
            Value::Text(_) => return Err("can't negate text".into()),
        },
        Expr::IsNull(inner, negated) => Value::of_truth(Some((eval(inner, table, scope, params)? == Value::Null) != *negated)),
        // The right side is read only when the left one has not decided the
        // answer, so `x <> 0 AND 10 / x > 1` does not divide by zero on the
        // row where `x` is 0.
        Expr::Binary(Op::And, a, b) => {
            let a = eval(a, table, scope, params)?.truth()?;
            if a == Some(false) {
                return Ok(Value::of_truth(Some(false)));
            }
            let b = eval(b, table, scope, params)?.truth()?;
            Value::of_truth(match (a, b) {
                (_, Some(false)) => Some(false),
                (Some(true), Some(true)) => Some(true),
                _ => None,
            })
        }
        Expr::Binary(Op::Or, a, b) => {
            let a = eval(a, table, scope, params)?.truth()?;
            if a == Some(true) {
                return Ok(Value::of_truth(Some(true)));
            }
            let b = eval(b, table, scope, params)?.truth()?;
            Value::of_truth(match (a, b) {
                (_, Some(true)) => Some(true),
                (Some(false), Some(false)) => Some(false),
                _ => None,
            })
        }
        Expr::Binary(op, a, b) => binary(*op, eval(a, table, scope, params)?, eval(b, table, scope, params)?)?,
    })
}

fn binary(op: Op, a: Value, b: Value) -> Result<Value, String> {
    if a == Value::Null || b == Value::Null {
        return Ok(Value::Null);
    }
    let overflow = || "an integer overflowed".to_string();
    Ok(match (op, &a, &b) {
        (Op::Eq | Op::Ne | Op::Lt | Op::Le | Op::Gt | Op::Ge, Value::Int(_), Value::Int(_))
        | (Op::Eq | Op::Ne | Op::Lt | Op::Le | Op::Gt | Op::Ge, Value::Text(_), Value::Text(_)) => {
            let order = a.sort_cmp(&b);
            Value::of_truth(Some(match op {
                Op::Eq => order.is_eq(),
                Op::Ne => order.is_ne(),
                Op::Lt => order.is_lt(),
                Op::Le => order.is_le(),
                Op::Gt => order.is_gt(),
                _ => order.is_ge(),
            }))
        }
        (Op::Add, Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(*y).ok_or_else(overflow)?),
        (Op::Sub, Value::Int(x), Value::Int(y)) => Value::Int(x.checked_sub(*y).ok_or_else(overflow)?),
        (Op::Mul, Value::Int(x), Value::Int(y)) => Value::Int(x.checked_mul(*y).ok_or_else(overflow)?),
        (Op::Div, Value::Int(_), Value::Int(0)) => return Err("division by zero".into()),
        (Op::Div, Value::Int(x), Value::Int(y)) => Value::Int(x.checked_div(*y).ok_or_else(overflow)?),
        (Op::Concat, Value::Text(x), Value::Text(y)) => Value::Text(format!("{x}{y}")),
        _ => return Err(format!("{op:?} can't take {} and {}", shown(&a), shown(&b))),
    })
}

fn keeps(filter: &Option<Expr>, table: &Table, scope: Scope, params: &[Value]) -> Result<bool, String> {
    match filter {
        None => Ok(true),
        Some(expr) => Ok(eval(expr, table, scope, params)?.truth()? == Some(true)),
    }
}

/// Whether `expr` is true on `row` of `table`: the `ON` of a join.
pub(crate) fn holds(expr: &Expr, table: &Table, row: &[Value], params: &[Value]) -> Result<bool, String> {
    Ok(eval(expr, table, Scope::Row(row), params)?.truth()? == Some(true))
}

fn count(expr: &Option<Expr>, table: &Table, params: &[Value], what: &str) -> Result<Option<usize>, String> {
    let Some(expr) = expr else { return Ok(None) };
    match eval(expr, table, Scope::None, params)? {
        Value::Int(n) if n >= 0 => Ok(Some(usize::try_from(n).unwrap_or(usize::MAX))),
        other => Err(format!("{what} must be a whole number from 0, not {}", shown(&other))),
    }
}

/// Sorts `keyed` by the ORDER BY expressions, each ascending or descending.
fn sort_by_order<T>(keyed: &mut [(Vec<Value>, T)], order: &[(Expr, bool)]) {
    keyed.sort_by(|(a, _), (b, _)| {
        for ((x, y), (_, descending)) in a.iter().zip(b).zip(order) {
            let o = x.sort_cmp(y);
            if o.is_ne() {
                return if *descending { o.reverse() } else { o };
            }
        }
        std::cmp::Ordering::Equal
    });
}

/// The OFFSET and LIMIT as row counts: how many to skip, how many to take.
fn window(offset: &Option<Expr>, limit: &Option<Expr>, table: &Table, params: &[Value]) -> Result<(usize, usize), String> {
    let skip = count(offset, table, params, "OFFSET")?.unwrap_or(0);
    let take = count(limit, table, params, "LIMIT")?.unwrap_or(usize::MAX);
    Ok((skip, take))
}

/// The column names a SELECT returns, in pick order.
fn column_names(table: &Table, picks: &[Pick]) -> Vec<String> {
    let mut columns = Vec::new();
    for pick in picks {
        match pick {
            // A joined column is `q.col` inside; its name outside is `col`.
            Pick::All => columns.extend(table.columns.iter().map(|c| c.name.rsplit('.').next().unwrap_or(&c.name).to_string())),
            Pick::Expr(_, label) => columns.push(label.clone()),
            Pick::Count => columns.push("count".into()),
        }
    }
    columns
}

/// Runs one statement that is not BEGIN, COMMIT or ROLLBACK (those belong
/// to the caller, who owns the copies).
pub fn run(tables: &mut Tables, statement: &Statement, params: &[Value]) -> Result<Output, String> {
    match statement {
        Statement::CreateTable { name, columns, if_not_exists } => {
            if tables.contains_key(name) {
                return if *if_not_exists { Ok(Output::default()) } else { Err(format!("table {name} is there already")) };
            }
            check_columns(columns)?;
            tables.insert(name.clone(), Table { columns: columns.clone(), rows: Vec::new() });
            Ok(Output::default())
        }
        Statement::DropTable { name, if_exists } => {
            if tables.remove(name).is_none() && !if_exists {
                return Err(format!("no table {name}"));
            }
            Ok(Output::default())
        }
        Statement::Insert { table: name, columns, rows } => {
            let table = tables.get(name).ok_or_else(|| format!("no table {name}"))?;
            let targets: Vec<usize> = match columns {
                Some(names) => names.iter().map(|n| table.column(n)).collect::<Result<_, _>>()?,
                None => (0..table.columns.len()).collect(),
            };
            if targets.iter().collect::<BTreeSet<_>>().len() != targets.len() {
                return Err("a column is named twice".into());
            }
            if table.rows.len() + rows.len() > MAX_ROWS {
                return Err(format!("a table holds {MAX_ROWS} rows at most"));
            }
            let mut copy = table.clone();
            let empty = vec![Value::Null; copy.columns.len()];
            for exprs in rows {
                if exprs.len() != targets.len() {
                    return Err(format!("{} values for {} columns", exprs.len(), targets.len()));
                }
                let mut row = empty.clone();
                for (expr, &target) in exprs.iter().zip(&targets) {
                    row[target] = eval(expr, table, Scope::None, params)?;
                }
                copy.rows.push(row);
            }
            copy.check()?;
            tables.insert(name.clone(), copy);
            Ok(Output { changed: rows.len(), ..Output::default() })
        }
        Statement::Update { table: name, set, filter } => {
            let table = tables.get(name).ok_or_else(|| format!("no table {name}"))?;
            let targets: Vec<(usize, &Expr)> = set.iter().map(|(n, e)| Ok((table.column(n)?, e))).collect::<Result<_, String>>()?;
            let mut copy = table.clone();
            let mut changed = 0;
            for (old, new) in table.rows.iter().zip(copy.rows.iter_mut()) {
                if keeps(filter, table, Scope::Row(&old[..]), params)? {
                    for (target, expr) in &targets {
                        new[*target] = eval(expr, table, Scope::Row(&old[..]), params)?;
                    }
                    changed += 1;
                }
            }
            copy.check()?;
            tables.insert(name.clone(), copy);
            Ok(Output { changed, ..Output::default() })
        }
        Statement::Delete { table: name, filter } => {
            let table = tables.get(name).ok_or_else(|| format!("no table {name}"))?;
            let mut kept = Vec::new();
            for row in &table.rows {
                if !keeps(filter, table, Scope::Row(&row[..]), params)? {
                    kept.push(row.clone());
                }
            }
            let changed = table.rows.len() - kept.len();
            if let Some(table) = tables.get_mut(name) {
                table.rows = kept;
            }
            Ok(Output { changed, ..Output::default() })
        }
        Statement::Select { table: name, alias, joins, picks, filter, group, having, order, limit, offset } => {
            // The names are rewritten first, so what follows sees one table
            // and plain names whether or not the query joins or qualifies.
            let mut exprs = Exprs { picks: picks.clone(), filter: filter.clone(), group: group.clone(), having: having.clone(), order: order.clone() };
            let joined;
            let table = if joins.is_empty() {
                let table = tables.get(name).ok_or_else(|| format!("no table {name}"))?;
                join::plain(name, alias.as_deref(), table, &mut exprs)?;
                table
            } else {
                joined = join::joined(tables, name, alias.as_deref(), joins, &mut exprs, params)?;
                &joined
            };
            let Exprs { picks, filter, group, having, order } = &exprs;
            let mut rows: Vec<&[Value]> = Vec::new();
            for row in &table.rows {
                let row: &[Value] = row;
                if keeps(filter, table, Scope::Row(row), params)? {
                    rows.push(row);
                }
            }
            // A bare `count(*)` picked on its own is an aggregate too: with
            // HAVING present the query runs as grouped, so HAVING is
            // evaluated over the one implicit group instead of being ignored.
            let grouped = !group.is_empty()
                || picks.iter().any(|p| matches!(p, Pick::Expr(e, _) if aggregate::has_agg(e)))
                || having.as_ref().map_or(false, aggregate::has_agg)
                || order.iter().any(|(e, _)| aggregate::has_agg(e))
                || (having.is_some() && picks.iter().any(|p| *p == Pick::Count));
            if having.is_some() && !grouped {
                return Err("HAVING needs GROUP BY or an aggregate".into());
            }
            if !grouped {
                // A plain SELECT names its columns whatever rows the table
                // holds, as in SQL: on an empty table no row is ever read,
                // so the names are checked before any row.
                for pick in picks {
                    if let Pick::Expr(e, _) = pick {
                        aggregate::check_columns(e, &table.columns)?;
                    }
                }
                if let Some(f) = filter {
                    aggregate::check_columns(f, &table.columns)?;
                }
                for (e, _) in order {
                    aggregate::check_columns(e, &table.columns)?;
                }
                // One output row per table row, and `count(*)` picked alone.
                let counting = picks.iter().any(|p| *p == Pick::Count);
                if counting && picks.iter().any(|p| *p != Pick::Count) {
                    return Err("count(*) can't be picked with anything else".into());
                }
                if !order.is_empty() {
                    let mut keyed = Vec::with_capacity(rows.len());
                    for row in rows {
                        let key: Vec<Value> = order.iter().map(|(e, _)| eval(e, table, Scope::Row(row), params)).collect::<Result<_, _>>()?;
                        keyed.push((key, row));
                    }
                    sort_by_order(&mut keyed, order);
                    rows = keyed.into_iter().map(|(_, row)| row).collect();
                }
                let (skip, take) = window(offset, limit, table, params)?;
                if counting {
                    // The count is one row, and OFFSET and LIMIT cut rows of
                    // the answer, not the rows that are counted: `LIMIT 1`
                    // keeps the count, `LIMIT 0` and `OFFSET 1` drop it.
                    let answer = vec![vec![Value::Int(rows.len() as i64); picks.len()]];
                    let rows = answer.into_iter().skip(skip).take(take).collect();
                    return Ok(Output { columns: vec!["count".into(); picks.len()], rows, changed: 0 });
                }
                let columns = column_names(table, picks);
                let mut out = Vec::new();
                for row in rows.into_iter().skip(skip).take(take) {
                    let mut values = Vec::with_capacity(columns.len());
                    for pick in picks {
                        match pick {
                            Pick::All => values.extend(row.iter().cloned()),
                            Pick::Expr(expr, _) => values.push(eval(expr, table, Scope::Row(row), params)?),
                            Pick::Count => {}
                        }
                    }
                    out.push(values);
                }
                return Ok(Output { columns, rows: out, changed: 0 });
            }
            // GROUP BY or an aggregate: one output row per group.
            if picks.iter().any(|p| *p == Pick::All) {
                return Err("SELECT * can't be used with GROUP BY or an aggregate".into());
            }
            for pick in picks {
                if let Pick::Expr(e, _) = pick {
                    aggregate::check_grouped(e, group)?;
                    aggregate::check_nested(e)?;
                    aggregate::check_types(e, &table.columns)?;
                    aggregate::check_columns(e, &table.columns)?;
                }
            }
            if let Some(f) = filter {
                // WHERE is read per row before the groups form: the columns it
                // names must exist whatever rows the table holds, but need not
                // be grouping columns.
                aggregate::check_columns(f, &table.columns)?;
            }
            if let Some(h) = having {
                aggregate::check_grouped(h, group)?;
                aggregate::check_nested(h)?;
                aggregate::check_types(h, &table.columns)?;
                aggregate::check_columns(h, &table.columns)?;
            }
            for (e, _) in order {
                aggregate::check_grouped(e, group)?;
                aggregate::check_nested(e)?;
                aggregate::check_types(e, &table.columns)?;
                aggregate::check_columns(e, &table.columns)?;
            }
            for e in group {
                aggregate::check_columns(e, &table.columns)?;
            }
            let mut groups: Vec<Vec<&[Value]>> = Vec::new();
            if group.is_empty() {
                groups.push(rows);
            } else {
                let mut by_key: BTreeMap<Vec<Value>, Vec<&[Value]>> = BTreeMap::new();
                for row in rows {
                    let key: Vec<Value> = group.iter().map(|e| eval(e, table, Scope::Row(row), params)).collect::<Result<_, _>>()?;
                    by_key.entry(key).or_default().push(row);
                }
                groups = by_key.into_values().collect();
            }
            let mut keyed: Vec<(Vec<Value>, Vec<Value>)> = Vec::new();
            for g in groups {
                if let Some(h) = having {
                    if eval(h, table, Scope::Group(&g[..]), params)?.truth()? != Some(true) {
                        continue;
                    }
                }
                let mut values = Vec::with_capacity(picks.len());
                for pick in picks {
                    match pick {
                        Pick::All => return Err("SELECT * can't be used with GROUP BY or an aggregate".into()),
                        Pick::Count => values.push(Value::Int(g.len() as i64)),
                        Pick::Expr(e, _) => values.push(eval(e, table, Scope::Group(&g[..]), params)?),
                    }
                }
                let keys: Vec<Value> = order.iter().map(|(e, _)| eval(e, table, Scope::Group(&g[..]), params)).collect::<Result<_, _>>()?;
                keyed.push((keys, values));
            }
            if !order.is_empty() {
                sort_by_order(&mut keyed, order);
            }
            let (skip, take) = window(offset, limit, table, params)?;
            let columns = column_names(table, picks);
            let out: Vec<Vec<Value>> = keyed.into_iter().skip(skip).take(take).map(|(_, row)| row).collect();
            Ok(Output { columns, rows: out, changed: 0 })
        }
        Statement::Begin | Statement::Commit | Statement::Rollback => Err("BEGIN, COMMIT and ROLLBACK are run by the database".into()),
    }
}

/// Whether a statement can change the tables.
pub fn writes(statement: &Statement) -> bool {
    !matches!(statement, Statement::Select { .. } | Statement::Begin | Statement::Commit | Statement::Rollback)
}
