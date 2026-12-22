"""
ID:          functional.cte.test_nested_ctes
ISSUE:       6349
TITLE:       Nested WITH clauses and lexical CTE name resolution
DESCRIPTION:
    Check nested queries, name hiding, recursive references, views and PSQL.
    Reject duplicate names, cycles and references outside their scope.
"""

import pytest
from firebird.qa import Action, db_factory, python_act

db = db_factory(init="create table t (id integer);")
act = python_act("db")

pytestmark = [pytest.mark.ai, pytest.mark.version(">=6.0")]

outer = "with x(n) as (select 10 from rdb$database) "
inner = "with x(n) as (select 20 from rdb$database) "
seq = """with recursive seq(n) as (
    select 1 from rdb$database
    union all select s.n + 1 from seq s where s.n < 3) """
cases = [
    ("derived table", outer + "select * from (with y as (select n+1 as v from x) select * from y) d", "11"),
    ("scalar", outer + "select (with y as (select n from x) select n from y) from x", "10"),
    ("exists", outer + """select n from x a where exists (
        with y(v) as (select 9 from rdb$database) select * from y where v < a.n)""", "10"),
    ("issue 6349", """with x as (select 6 as num from rdb$database)
        select count(*) from rdb$relations r cross join x
        where r.rdb$relation_name = 'T' and not exists (
            with y as (select 6 as num from rdb$database)
            select * from y join rdb$relation_fields rf on 1=1
            where rf.rdb$relation_name=r.rdb$relation_name and rf.rdb$field_position>y.num)""", "1"),
    ("shadow and restore", outer + "select (" + inner + "select n from x), n from x", "20 10"),
    ("siblings", outer + "select (" + inner + "select n from x), (with y as (select * from x) select n from y) from x", "20 10"),
    ("lexical binding", """with x(n) as (select 10 from rdb$database), y as (select n from x)
        select * from (with x(n) as (select 20 from rdb$database)
        select x.n as a, y.n as b from x cross join y) d""", "20 10"),
    ("nested definition", """with x as (with y(n) as (select 12 from rdb$database)
        select n from y) select n from x""", "12"),
    ("three levels", outer + """select (with y(m) as (select n+1 from x)
        select (with z(k) as (select m+1 from y) select k from z) from y) from x""", "12"),
    ("quoted names", outer + """select (with "x"(n) as (select 3 from rdb$database)
        select n from "x") from x""", "3"),
    ("union", outer + "select n from x union all select n from (" + inner + "select n from x) d order by 1", "10 20"),
    ("recursive inside", outer + "select n, (" + seq + "select sum(n) from seq) from x", "10 6"),
    ("outer recursion", seq + "select (with y as (select n from seq) select sum(n) from y) from rdb$database", "6"),
    ("two recursions", seq + "select n, (" + seq + "select sum(n) from seq) from seq order by n", "1 6 2 6 3 6"),
    ("recursive anchor", """with recursive r(n) as (
        with seed(n) as (select 1 from rdb$database)
        select n from seed union all select n+1 from r where n<3)
        select sum(n) from r""", "6"),
    ("shadow recursive name", """with recursive x as (
        with x(n) as (select 7 from rdb$database) select * from x)
        select * from x""", "7"),
    ("recursive aliases", seq + """select (with recursive r(n) as (
        select n from seq where n=1 union all select a.n+1 from r a where a.n<3)
        select sum(n) from r) from rdb$database""", "6"),
    ("recursive member", """with recursive x(n) as (
        select 1 from rdb$database union all
        select a.n + (with step(v) as (select 1 from rdb$database) select v from step)
        from x a where a.n < 3) select sum(n) from x""", "6"),
    ("alias differs from definition", outer + """select w.n from (
        with y as (select * from x) select * from y x) w""", "10"),
    ("view", "create view v as " + outer + """select * from (
        with y as (select n+5 as m from x) select * from y) d;
        commit;
        select * from v""", "15"),
    ("psql", """set term ^;
        execute block returns (v integer) as begin
            with x(n) as (select 8 from rdb$database)
            select (with y as (select n from x) select n from y) from x into :v;
            suspend;
        end^
        set term ;^
        commit""", "8"),
    ("existing recursion", seq + "select sum(n) from seq", "6"),
    ("existing flat CTE", outer + "select n from x", "10"),
]
errors = [
    ("leak", outer + "select (with y as (select n from x) select n from y), (select n from y) from x", "-204"),
    ("no inner capture", "with a as (select * from hidden_cte) select (with hidden_cte(n) as (select 1 from rdb$database) select n from a) from rdb$database", "-204"),
    ("duplicate", outer + "select (with y as (select n from x), y as (select n from x) select * from y) from x", "-204"),
    ("cycle", outer + "select (with y as (select * from z), z as (select * from y) select * from y) from x", "cyclic"),
    ("self reference", outer + "select (with y as (select * from y) select * from y) from x", "cyclic"),
    ("unused invalid", outer + "select (with y as (select * from missing_table) select n from x) from x", "-204"),
]


def parameters(items):
    return [pytest.param(sql, expected, id=name.replace(" ", "-"))
            for name, sql, expected in items]


@pytest.mark.parametrize("sql, expected", parameters(cases))
def test_result(act: Action, sql, expected):
    act.isql(switches=["-q", "-b"], input=f"set heading off;\n{sql};\n")
    assert " ".join(act.stdout.split()) == expected


@pytest.mark.parametrize("sql, diagnostic", parameters(errors))
def test_error(act: Action, sql, diagnostic):
    act.isql(switches=["-q", "-b"], input=f"{sql};\n", combine_output=True)
    assert act.return_code != 0, act.stdout
    assert diagnostic in act.stdout.lower()
