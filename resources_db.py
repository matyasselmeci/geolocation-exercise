#!/usr/bin/env python3
# pyright: reportDeprecated=false, reportImplicitStringConcatenation=false, reportOptionalMemberAccess=true, reportUnusedCallResult=false
"""
resources_db

Queries Topology for resource information and writes the results to a SQLite
file.

Adapted from resources-to-db in matyaasselmeci/cestats (which was written
to generate stats on hosted CEs serving US resources).
"""

import http.client
import sqlite3
import sys
import typing as t
import xml.etree.ElementTree as ET
from urllib.parse import urlencode
from urllib.request import urlopen

US_TLDS = {"net", "gov", "edu", "org", "com"}
WAYS_TO_SPELL_UNITED_STATES = {
    "united states",
    "us",
    "usa",
    "united states of america",
    "u.s.a",
    "puerto rico",
    "unites states",
}


class ResourceError(Exception):
    pass


def strtobool(a_str: str) -> bool:
    return a_str.lower().strip() in {"y", "yes", "1", "on", "true", "t"}


def is_us_fqdn(fqdn: str) -> bool:
    # special cases
    if fqdn.endswith(".cancercomputer.com"):
        return False
    if fqdn.endswith(".slateci.io") or fqdn.endswith("chtc.io"):
        return True

    tld = fqdn.split(".")[-1]
    return tld in US_TLDS


def is_hosted_fqdn(fqdn: str) -> bool:
    return (fqdn.startswith("hosted-ce") or fqdn.startswith("pearc-ce")) and (
        fqdn.endswith(".grid.uchicago.edu") or fqdn.endswith("opensciencegrid.org")
    )


def get_tree(params: t.Mapping[str, str]):
    url = "https://topology.opensciencegrid.org/rgsummary/xml?" + urlencode(params)
    result: http.client.HTTPResponse = urlopen(url)  # pyright: ignore[reportAny]
    return ET.fromstring(result.read())


def get_resources_with_fqdns_and_services(
    resourcegroup: ET.Element,
) -> list[tuple[ET.Element, str, list[ET.Element]]]:
    resources = resourcegroup.findall("./Resources/Resource")

    # Can't use a list comprehension without angering type checkers.
    ret: list[tuple[ET.Element, str, list[ET.Element]]] = []
    for res in resources:
        fqdn_elem = res.find("./FQDN")
        services_elems = res.findall("./Services/Service")
        if fqdn_elem is None:
            continue
        text = fqdn_elem.text or ""
        ret.append((res, text.strip(), services_elems))
    return ret


def safe_find_text(elem: ET.Element, match: str) -> str:
    matchelem = elem.find(match)
    if matchelem is not None:
        # ^^ must test for None - matchelem is false-ish if it has no children
        return safe_elem_text(matchelem)
    else:
        return ""


def safe_elem_text(elem: t.Optional[ET.Element]) -> str:
    if elem is not None and elem.text is not None:
        return elem.text.strip()
    else:
        return ""


def create_tables_and_views(db: sqlite3.Connection):
    db.executescript("""
        DROP TABLE IF EXISTS resourcegroup;

        CREATE TABLE resourcegroup
        (
            name         TEXT PRIMARY KEY,
            facility     TEXT,
            addressline1 TEXT,
            city         TEXT,
            country      TEXT,
            latitude     REAL,
            longitude    REAL,
            state        TEXT,
            zipcode      TEXT
        );

        DROP TABLE IF EXISTS resource;

        CREATE TABLE resource
        (
            name                 TEXT PRIMARY KEY,
            active               INTEGER,
            fqdn                 TEXT,
            hosted               INTEGER,
            prod                 INTEGER,
            us                   INTEGER,
            resourcegroup        TEXT,
            description          TEXT,
            wlcg_accounting_name TEXT,
            tags                 TEXT,
            FOREIGN KEY (resourcegroup)
                REFERENCES resourcegroup (name)
        );

        DROP TABLE IF EXISTS service;

        CREATE TABLE service
        (
            name          TEXT,
            resource_name TEXT,
            description   TEXT,
            UNIQUE (name, resource_name),
            FOREIGN KEY (resource_name)
                REFERENCES resource (name)
        );
        """)
    add_service_view(db, "ce", "CE", ["hosted", "prod", "us", "tags"])
    add_service_view(db, "submit_node", "Submit Node", ["prod", "us"])
    add_service_view(db, "gridftp", "GridFtp")
    add_service_view(db, "xcache", "XRootD cache server")
    add_service_view(db, "xorigin", "XRootD origin server")
    add_service_view(db, "pcache", "Pelican cache")
    add_service_view(db, "porigin", "Pelican origin")
    add_service_view(db, "ep", "Execution Endpoint")


def add_service_view(
    db: sqlite3.Connection,
    view_name: str,
    service_name: str,
    extra_columns: t.Optional[list[str]] = None,
):
    service_columns = [
        "resource.name",
        "active",
        "fqdn",
        "resourcegroup",
        "resource.description",
    ] + (extra_columns or [])

    script = (
        f"""
DROP VIEW IF EXISTS {view_name};
CREATE VIEW {view_name}
AS
SELECT
"""
        + ",\n".join(service_columns)
        + f"""
FROM resource
INNER JOIN service ON resource.name = service.resource_name
WHERE service.name = '{service_name}'
;
"""
    )
    return db.executescript(script)


def parse_and_store_resourcegroup(
    cursor: sqlite3.Cursor, resourcegroup: ET.Element
) -> dict[str, t.Union[str, float]]:
    rg_dict: dict[str, t.Union[str, float]] = dict()
    rg_dict["name"] = safe_find_text(resourcegroup, "./GroupName")
    if not rg_dict["name"]:
        # name is required
        return {}
    rg_dict["facility"] = safe_find_text(resourcegroup, "./Facility/Name")
    # Map XML elements under Site to columns
    # fmt:off
    for colname, elemname in [
        ("addressline1",    "AddressLine1"),
        ("city",            "City"),
        ("country",         "Country"),
        ("latitude",        "Latitude"),
        ("longitude",       "Longitude"),
        ("state",           "State"),
        ("zipcode",         "Zipcode"),
    ]:
    # fmt:on
        val: t.Union[str, float] = safe_find_text(resourcegroup, f"./Site/{elemname}")
        try:
            if elemname in {"Latitude", "Longitude"}:
                val = float(val)
        except ValueError:
            pass
        rg_dict[colname] = val

    try:
        # fmt:off
        cursor.execute(
            "INSERT INTO resourcegroup "
            "( name,  facility,  addressline1,  city,  country,  latitude,  longitude,  state,  zipcode) "
            "VALUES "
            "(:name, :facility, :addressline1, :city, :country, :latitude, :longitude, :state, :zipcode)",
            rg_dict,
        )
        # fmt:on
    except sqlite3.IntegrityError as err:
        print("Could not insert ResourceGroup %r: %s" % (rg_dict, err), file=sys.stderr)
        return {}

    return rg_dict


def parse_and_store_resource(
    cursor: sqlite3.Cursor,
    fqdn: str,
    prod: bool,
    res: ET.Element,
    resourcegroup_name: str,
    country: str,
) -> dict[str, t.Any]:
    res_dict: dict[str, t.Any] = {}
    res_dict["name"] = safe_find_text(res, "./Name")
    if not res_dict["name"]:
        return {}  # name is required
    res_dict["active"] = strtobool(safe_find_text(res, "./Active"))
    res_dict["fqdn"] = fqdn.lower()
    res_dict["hosted"] = is_hosted_fqdn(fqdn)
    res_dict["us"] = (
        country.lower() in WAYS_TO_SPELL_UNITED_STATES if country else is_us_fqdn(fqdn)
    )
    res_dict["description"] = safe_find_text(res, "./Description")
    res_dict["tags"] = ",".join(
        sorted(safe_elem_text(e).upper() for e in res.findall("./Tags/Tag"))
    )
    res_dict["wlcg_accounting_name"] = None
    wlcg_accounting_name_elem = res.find("./WLCGInformation/AccountingName")
    if (
        wlcg_accounting_name_elem is not None
        and wlcg_accounting_name_elem.text is not None
    ):
        res_dict["wlcg_accounting_name"] = wlcg_accounting_name_elem.text.strip()
    res_dict["prod"] = prod
    res_dict["resourcegroup"] = resourcegroup_name

    try:
        # fmt:off
        cursor.execute(
            "INSERT INTO resource "
            "( name,  active,  fqdn,  hosted,  prod,  us,  wlcg_accounting_name,  resourcegroup,  description,  tags) "
            "VALUES "
            "(:name, :active, :fqdn, :hosted, :prod, :us, :wlcg_accounting_name, :resourcegroup, :description, :tags)",
            res_dict
        )
        # fmt:on
    except sqlite3.IntegrityError as err:
        print("Could not insert Resource %r: %s" % (res_dict, err), file=sys.stderr)
        return {}
    return res_dict


def parse_and_store_services(
    cursor: sqlite3.Cursor, resource_name: str, services: t.Sequence[ET.Element]
):
    for svc in services:
        svc_name = safe_find_text(svc, "./Name")
        svc_description = safe_find_text(svc, "./Description")
        cursor.execute(
            "INSERT INTO service (name, resource_name, description) "
            "VALUES (?, ?, ?)",
            (svc_name, resource_name, svc_description),
        )


def main(argv: t.Sequence[str] = ()) -> int:
    argv = argv or sys.argv
    try:
        dbname = argv[1]
    except IndexError:
        dbname = "resources.sqlite"

    db = sqlite3.connect(dbname)

    create_tables_and_views(db)

    # Inefficient but the gridtype is a characteristic of the RG, not the
    # resource, so the XML queries would have been more annoying
    prod_tree = get_tree({"gridtype": "on", "gridtype_1": "on"})
    itb_tree = get_tree({"gridtype": "on", "gridtype_2": "on"})

    cursor = db.cursor()
    for tree, prod in [(prod_tree, True), (itb_tree, False)]:
        for resourcegroup in tree.findall("./ResourceGroup"):
            resources = get_resources_with_fqdns_and_services(resourcegroup)
            if not resources:  # skip RGs with no resources
                continue

            rg_dict = parse_and_store_resourcegroup(cursor, resourcegroup)
            if not rg_dict:  # skip rg's that don't have required attributes
                continue
            resourcegroup_name = str(rg_dict["name"])
            country = str(rg_dict["country"])

            for res, fqdn, services in resources:
                res_dict = parse_and_store_resource(
                    cursor, fqdn, prod, res, resourcegroup_name, country
                )
                if not res_dict:  # skip resources that couldn't be added to the DB
                    continue
                parse_and_store_services(
                    cursor,
                    str(res_dict["name"]),  # pyright: ignore[reportAny]
                    services,
                )

    db.commit()

    return 0


if __name__ == "__main__":
    sys.exit(main())
