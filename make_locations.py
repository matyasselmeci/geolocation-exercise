#!/usr/bin/env python3
# pyright: reportUnusedCallResult=false

import argparse
import csv
import os
import sqlite3
import sys
import typing as t
from collections.abc import (
    Sequence,
)

if __name__ == "__main__" and __package__ is None:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))


import resources_db
import sites_table

RESOURCES_FILE = "resources.sqlite"
SITES_FILE = "sites.sqlite"


class Location(t.NamedTuple):
    glidein_resourcename: str
    latitude: float
    longitude: float


# fmt: off
# These locations where neither GLIDEIN_ResourceName nor GLIDEIN_Site matches
# to a resource in Topology and a human has to do the matching by hand.
MANUAL_LOCATIONS = {
    "AGLT2":                   (42.291637,  -83.71831),
    "BNL-ATLAS":               (40.868386,  -72.878366),
    "FIU_HPCOSG_CE":           (25.757,     -80.374),
    "GPGrid":                  (41.85143,   -88.242767),
    "JetStreamIU":             (39.14351,   -86.523608),
    "JetStreamTACC":           (30.390170,  -97.726038),
    "U of U Compute Element":  (40.765929, -111.848786),
    "UCHICAGO-SLATE":          (41.791219,  -87.601384),
    "UConn-OSG":               (41.8084,    -72.2495),
    "USCMS-FNAL-WC1":          (41.841368,  -88.255057),
    "uprm-cms":                (18.211578,  -67.140884),
}
# fmt: on


def open_db() -> sqlite3.Connection:
    """
    Initialize the in-memory database.  We actually load the tables from two
    different databases and do joins against them.
    """
    conn = sqlite3.connect(":memory:")

    conn.execute("ATTACH DATABASE ? AS res;", (RESOURCES_FILE,))
    conn.execute("ATTACH DATABASE ? AS st;", (SITES_FILE,))

    return conn


def get_ce_locations(conn: sqlite3.Connection) -> dict[str, Location]:
    """
    Return GLIDEIN_ResourceName, Latitude, and Longitude for the CEs in the
    factory that match a CE registered in Topology.

    The factory attribute GLIDEIN_ResourceName is compared against the
    Topology Resource Name, and the factory GLIDEIN_Site is compared against
    the Topology ResourceGroup GroupName; if either pairs of strings match,
    case-insensitively, then they are assumed to refer to the same CE.
    """
    result: dict[str, Location] = {}
    rows: list[tuple[str, float, float]] = conn.execute("""
        SELECT DISTINCT glidein_resourcename, rg.latitude, rg.longitude
        FROM res.ce AS ce
        INNER JOIN st.sites_table AS sites_table
        ON (lower(glidein_resourcename) = lower(ce.name)
        OR lower(glidein_site) = lower(ce.resourcegroup))
        INNER JOIN res.resourcegroup AS rg
        ON ce.resourcegroup = rg.name;
    """).fetchall()
    for row in rows:
        key = row[0].lower()
        result[key] = Location(*row)
    return result


def get_ep_locations(conn: sqlite3.Connection) -> dict[str, Location]:
    """
    Return the Topology Resource Name, Latitude, and Longitude for all the
    EPs (Resources that have a Service with a Service Type "Execution Endpoint")
    in Topology.

    It is assumed that the Topology Resource Name matches the GLIDEIN_ResourceName
    of a container EP in the OSPool, but unlike with CEs, we can't actually
    check.
    """
    result: dict[str, Location] = {}
    rows: list[tuple[str, float, float]] = conn.execute("""
        SELECT DISTINCT ep.name, rg.latitude, rg.longitude
        FROM res.ep AS ep
        INNER JOIN res.resourcegroup AS rg
        ON ep.resourcegroup = rg.name;
    """).fetchall()
    for row in rows:
        key = row[0].lower()
        result[key] = Location(*row)
    return result


def get_locations(conn: sqlite3.Connection) -> list[Location]:
    """
    Return GLIDEIN_ResourceName, latitude, and longitude for the CEs and EPs
    registered in Topology, as a list, removing duplicates.
    """
    result: list[Location] = []
    tmp: dict[str, Location] = get_ce_locations(conn)
    tmp.update(get_ep_locations(conn))
    result = list(tmp.values())
    return result


def get_unknowns(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """
    Return GLIDEIN_ResourceName and GLIDEIN_Site for sites in the table where
    we cannot find a matching Topology resource.
    """
    result = conn.execute("""
        SELECT sites_table.glidein_resourcename, sites_table.glidein_site
        FROM st.sites_table AS sites_table
        LEFT OUTER JOIN res.resource AS resource
        ON (lower(sites_table.glidein_resourcename) = lower(resource.name)
        OR lower(sites_table.glidein_site) = lower(resource.resourcegroup))
        WHERE resource.name IS NULL;
        """).fetchall()
    return result


def write_locations(locations: list[Location], outfile: str) -> None:
    with open(outfile, "w") as outfh:
        writer = csv.writer(outfh, "excel-tab")
        writer.writerow(["glidein_resourcename", "latitude", "longitude"])
        for location in locations:
            writer.writerow(location)
    print(len(locations), "locations were written to", outfile)


def get_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--reuse",
        action="store_true",
        help=f"Reuse existing {RESOURCES_FILE} or {SITES_FILE} if they exist",
    )
    parser.add_argument(
        "--clean",
        dest="reuse",
        action="store_false",
        help=f"Always create new {RESOURCES_FILE} and {SITES_FILE} (the default)",
    )
    return parser


def main(argv: Sequence[str] = ()):
    argv = argv or sys.argv
    args = get_parser().parse_args(argv[1:])
    reuse = t.cast(bool, args.reuse)

    if not (reuse and os.path.exists(RESOURCES_FILE)):
        ret = resources_db.main([argv[0], RESOURCES_FILE])
        if ret != 0:
            raise RuntimeError(f"resources_db.main returned {ret}")
    if not (reuse and os.path.exists(SITES_FILE)):
        ret = sites_table.main([argv[0], "-o", SITES_FILE, "--no-container", "--downed"])
        # ^^ -no-container because we look up containers from topology only;
        #    -downed to include resources in downtime
        if ret != 0:
            raise RuntimeError(f"sites_table.main returned {ret}")

    db = open_db()
    locations = get_locations(db)
    unknowns = get_unknowns(db)
    remaining_unknowns: list[tuple[str, str]] = []
    for unk in unknowns:
        if unk[0] in MANUAL_LOCATIONS:
            lat, long = MANUAL_LOCATIONS[unk[0]]
            locations.append(Location(unk[0], lat, long))
        else:
            remaining_unknowns.append(unk)

    write_locations(locations, "locations.tsv")

    if remaining_unknowns:
        print(
            "*** The following %d locations could not be mapped ***"
            % len(remaining_unknowns)
        )
        print()
        FMT_STRING = "%-40s %s"
        print(FMT_STRING % ("GLIDEIN_ResourceName", "GLIDEIN_Site"))
        print(FMT_STRING % ("--------------------", "------------"))
        for unk in remaining_unknowns:
            print(FMT_STRING % unk)
    else:
        print("All locations were mapped")


if __name__ == "__main__":
    sys.exit(main())
