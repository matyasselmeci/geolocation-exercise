#!/usr/bin/env python3
# pyright: reportDeprecated=false, reportImplicitStringConcatenation=false, reportInvalidCast=false, reportUnusedCallResult=false
"""
sites_table

Get a table of GLIDEIN_ResourceName and GLIDEIN_Site from the OSPool Factory
and Collector. Writes to a CSV file by default, but can be specified to
write to a TSV or SQLite file.

Adapted from get_sites_table.py from the PelicanPlatform/ci-testing repo.
"""

import csv
import shlex
import sqlite3
import subprocess as sp
import sys
import typing as t
from argparse import ArgumentParser

FACTORY_CONSTRAINTS = [
    'MyType=="glidefactory"',
    "!isUndefined(GLIDEIN_ResourceName)",
    "!isUndefined(GLIDEIN_Site)",
    (
        'StringListIMember("OSGVO", GLIDEIN_Supported_VOs) '
        '|| StringListIMember("OSGVOGPU", GLIDEIN_Supported_VOs)'
    ),
    '!Regexp("CancerComputer", GLIDEIN_ResourceName)',
]


CONTAINER_CONSTRAINTS = [
    "IsOsgVoContainer",
    "!isUndefined(GLIDEIN_ResourceName)",
    "!isUndefined(GLIDEIN_Site)",
]


COLUMNS = ["GLIDEIN_ResourceName", "GLIDEIN_Site"]


T_Sites_Table = list[tuple[str, ...]]


class Args(t.Protocol):
    poolname: str
    output: str
    container: bool
    downed: bool


class Pool(t.NamedTuple):
    """
    cm: The central manager of the pool.
    factories: The factories creating Glideins that will join the pool.
    container_constraint: An expression to distinguish pilots between this pool
                and others. (Container pilots only)
    min_factory: The minimum number of factory entries the query should
                return.  If it doesn't return at least this many entries,
                the query is considered to have failed.
    min_container: The minimum number of container pilot sites the query
                should return.  If it doesn't return at least this many
                entries, the query is considered to have failed.
    """

    cm: str
    factories: list[str]
    container_constraint: str
    min_factory: int
    min_container: int


POOLS = {
    "production": Pool(
        cm="cm-1.ospool.osg-htc.org",
        factories=["gfactory-1.osg-htc.org"],
        container_constraint="!(Is_ITB_Site?:false)",
        min_factory=5,
        min_container=3,
    ),
    "itb": Pool(
        cm="cm-1.ospool-itb.osg-htc.org",
        factories=["gfactory-itb-1.osg-htc.org"],
        container_constraint="Is_ITB_Site?:false",
        min_factory=5,
        min_container=0,
    ),
}


def eprint(*args: object, **kwargs: t.Any) -> None:  # pyright: ignore[reportAny]
    """Convenience for printing a message to stderr"""
    kwargs["file"] = sys.stderr
    print(*args, **kwargs)  # pyright: ignore[reportAny]


def factory_entries(pool: Pool, downed: bool = False) -> T_Sites_Table:
    """
    Query the factory for pilot entries.

    pool: Which pool to query the factories of
    downed: Include resources even if they are in downtime
    """
    entries: set[tuple[str, ...]] = set()
    for factory in pool.factories:
        args = ["condor_status", "-pool", factory, "-any"]
        for const in FACTORY_CONSTRAINTS:
            args += ["-const", const]
        if not downed:
            args += ["-const", "!GLIDEIN_In_Downtime"]
        args += ["-af:t"] + COLUMNS
        ret = sp.run(args, encoding="latin-1", stdout=sp.PIPE)
        if ret.returncode != 0:
            eprint(
                f"Error code {ret.returncode} querying factory {factory}; see above for details."
            )
        else:
            new_entries = {
                tuple(li.split("\t", 1)) for li in ret.stdout.splitlines() if "\t" in li
            }
            entries.update(new_entries)
    if len(entries) < pool.min_factory:
        raise RuntimeError(
            f"Fewer than {pool.min_factory} results returned from factory query"
        )
    return sorted(entries)


def container_pilots(pool: Pool) -> T_Sites_Table:
    """
    Query the pool for container pilots.
    """
    args = ["condor_status", "-pool", pool.cm, "-const", pool.container_constraint]
    for const in CONTAINER_CONSTRAINTS:
        args += ["-const", const]
    args += ["-af:t"] + COLUMNS
    ret = sp.run(args, encoding="latin-1", stdout=sp.PIPE, check=True)
    new_entries = {
        tuple(li.split("\t", 1)) for li in ret.stdout.splitlines() if "\t" in li
    }
    if len(new_entries) < pool.min_container:
        raise RuntimeError(
            f"Fewer than {pool.min_container} results returned from pool query"
        )
    return sorted(new_entries)


def get_sites_table(
    poolname: str, container: bool = True, downed: bool = False
) -> T_Sites_Table:
    """
    Get the combined table of factory pilots and (optionally) container pilots.
    """
    if poolname not in POOLS:
        raise ValueError(f"Invalid pool {poolname}")
    result = factory_entries(POOLS[poolname], downed=downed)
    if container:
        result += container_pilots(POOLS[poolname])
    return result


def write_sites_table(
    sites_table: T_Sites_Table,
    output_fh: t.TextIO,
    dialect: str = "excel",
):
    """
    Write the sites table to a file in CSV or TSV format
    """
    writer = csv.writer(output_fh, dialect=dialect)
    writer.writerows(sites_table)


def write_sites_db(sites_table: T_Sites_Table, output_db: sqlite3.Connection):
    """
    Write the sites table to a file in SQLite3 format
    """
    cursor = output_db.cursor()
    cursor.executescript("""
        DROP TABLE IF EXISTS sites_table;
        CREATE TABLE sites_table
        (
            glidein_resourcename TEXT,
            glidein_site         TEXT
        );
        """)
    for row in sites_table:
        cursor.execute("INSERT INTO sites_table VALUES (?, ?)", (row[0], row[1]))
    output_db.commit()


def get_args(argv: t.Sequence[str]):
    """Parse and validate arguments"""
    parser = ArgumentParser()
    parser.add_argument(
        "--production",
        action="store_const",
        const="production",
        dest="poolname",
        help="Query the production pool",
    )
    parser.add_argument(
        "--itb",
        action="store_const",
        const="itb",
        dest="poolname",
        help="Query the ITB pool",
    )
    parser.add_argument(
        "--no-container",
        action="store_false",
        dest="container",
        help="Do not include container pilots in the table",
    )
    parser.add_argument(
        "--downed",
        action="store_true",
        dest="downed",
        help="Include resources even if they are in downtime",
    )
    parser.add_argument(
        "--output",
        "-o",
        help="Output file name.  If ending with .tsv or .tab, it will be written in "
        "TSV format.  If ending .sqlite, .sqlite3, or .db, it will be written in "
        "SQLite format.  Otherwise, it will be written in CSV format."
        "Default: 'sites-table.csv' for production, 'sites-table-itb.csv' for ITB. "
        "Use '-' for stdout.",
    )

    parser.set_defaults(poolname="production", output="", container=True, downed=False)
    args = t.cast(Args, parser.parse_args(argv[1:]))
    if not args.output:
        if args.poolname == "itb":
            args.output = "sites-table-itb.csv"
        else:
            args.output = "sites-table.csv"
    return args


def main(argv: t.Sequence[str] = ()):
    args = get_args(argv or sys.argv)
    try:
        sites_table = get_sites_table(args.poolname, args.container, args.downed)
    except FileNotFoundError as err:
        eprint("Unable to invoke condor tools:", err)
        return 127
    except sp.CalledProcessError as err:
        if isinstance(err.cmd, list):  # pyright: ignore[reportAny]
            cmd = "  ".join(
                shlex.quote(it)  # pyright: ignore[reportUnknownArgumentType]
                for it in err.cmd  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            )
        else:
            cmd = err.cmd  # pyright: ignore[reportAny]
        eprint("Unable to get part of sites table:")
        eprint("exit code %d from command: %s" % (err.returncode, cmd))
        return 1
    except RuntimeError as err:
        eprint(err)
        return 3

    output_db = None
    output_fh = None

    extension = args.output.rpartition(".")[2].lower()

    if extension in {"db", "sqlite", "sqlite3"}:
        output_db = sqlite3.connect(args.output)
        write_sites_db(sites_table, output_db)
        print(len(sites_table), "sites were written to", args.output)
    else:
        if args.output == "-":
            output_fh = sys.stdout
        else:
            output_fh = open(args.output, "w")
        try:
            if extension in {"tsv", "tab"}:
                dialect = "excel-tab"
            else:
                dialect = "excel"
            write_sites_table(sites_table, output_fh, dialect)
        finally:
            if output_fh is not sys.stdout:
                output_fh.close()
                print(len(sites_table), "sites were written to", args.output)

    return 0


if __name__ == "__main__":
    sys.exit(main())
