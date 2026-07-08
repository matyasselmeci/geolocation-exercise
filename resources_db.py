#!/usr/bin/env python3
"""Gets a list of CEs w/ FQDN hosted-ce*"""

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


def strtobool(a_str: str) -> bool:
    return a_str.lower().strip() in {"y", "yes", "1", "on", "true", "t"}


def is_us_fqdn(fqdn):
    # special cases
    if fqdn.endswith(".cancercomputer.com"):
        return False
    if fqdn.endswith(".slateci.io") or fqdn.endswith("chtc.io"):
        return True

    tld = fqdn.split(".")[-1]
    return tld in US_TLDS


def is_hosted_fqdn(fqdn):
    return (fqdn.startswith("hosted-ce") or fqdn.startswith("pearc-ce")) and (
        fqdn.endswith(".grid.uchicago.edu") or fqdn.endswith("opensciencegrid.org")
    )


def get_tree(params: t.Mapping[str, str]):
    url = "https://topology.opensciencegrid.org/rgsummary/xml?" + urlencode(params)
    result: http.client.HTTPResponse = urlopen(url)  # pyright: ignore[reportAny]
    return ET.fromstring(result.read())


def get_resources_with_fqdns_and_services(resourcegroup):
    resources = resourcegroup.findall("./Resources/Resource")
    return [
        (res, res.find("./FQDN").text.strip(), res.findall("./Services/Service"))
        for res in resources
        if res.find("./FQDN") is not None and res.find("./Services/Service") is not None
    ]


def safe_find_text(elem: ET.Element, match: str) -> str:
    try:
        return safe_elem_text(elem.find(match))
    except AttributeError:
        return ""


def safe_elem_text(elem: ET.Element) -> str:
    return elem.text.strip() if hasattr(elem, "text") else ""


def create_tables_and_views(db):
    db.executescript(
        """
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
        """
    )
    add_service_view(db, "ce", "CE", ["hosted", "prod", "us", "tags"])
    add_service_view(db, "submit_node", "Submit Node", ["prod", "us"])
    add_service_view(db, "gridftp", "GridFtp")
    add_service_view(db, "xcache", "XRootD cache server")
    add_service_view(db, "xorigin", "XRootD origin server")
    add_service_view(db, "pcache", "Pelican cache")
    add_service_view(db, "porigin", "Pelican origin")
    add_service_view(db, "ep", "Execution Endpoint")


def add_service_view(
    db, view_name: str, service_name: str, extra_columns: t.List[str] = None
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


def parse_and_store_resourcegroup(cursor, resourcegroup):
    rg_dict = dict()
    rg_dict["name"] = resourcegroup.find("./GroupName").text.strip()
    rg_dict["facility"] = resourcegroup.find("./Facility/Name").text.strip()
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
        val = safe_find_text(resourcegroup, f"./Site/{elemname}")
        try:
            if elemname in {"Latitude", "Longitude"}:
                val = float(val)
        except ValueError:
            pass
        rg_dict[colname] = val
    # fmt:off
    cursor.execute(
        "INSERT INTO resourcegroup "
        "( name,  facility,  addressline1,  city,  country,  latitude,  longitude,  state,  zipcode) "
        "VALUES "
        "(:name, :facility, :addressline1, :city, :country, :latitude, :longitude, :state, :zipcode)",
        rg_dict,
    )
    # fmt:on
    return rg_dict


def parse_and_store_resource(cursor, fqdn, prod, res, resourcegroup_name, country):
    name = res.find("./Name").text.strip()
    active = strtobool(res.find("./Active").text.strip())
    fqdn = fqdn.lower()
    hosted = is_hosted_fqdn(fqdn)
    us = (
        country.lower() in WAYS_TO_SPELL_UNITED_STATES
        if country
        else is_us_fqdn(fqdn)
    )
    description = res.find("./Description").text.strip()
    tags = ",".join(
        sorted(safe_elem_text(e).upper() for e in res.findall("./Tags/Tag"))
    )
    wlcg_accounting_name = None
    wlcg_accounting_name_elem = res.find("./WLCGInformation/AccountingName")
    if (
            wlcg_accounting_name_elem is not None
            and wlcg_accounting_name_elem.text is not None
    ):
        wlcg_accounting_name = wlcg_accounting_name_elem.text.strip()
    cursor.execute(
        "INSERT INTO resource (name, active, fqdn, hosted, prod, us, wlcg_accounting_name, resourcegroup, description, tags) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            name,
            active,
            fqdn,
            hosted,
            prod,
            us,
            wlcg_accounting_name,
            resourcegroup_name,
            description,
            tags,
        ),
    )
    return name


def parse_and_store_services(cursor, resource_name, services):
    for svc in services:
        svc_name = svc.find("./Name").text.strip()
        svc_description = svc.find("./Description").text.strip()
        cursor.execute(
            "INSERT INTO service (name, resource_name, description) "
            "VALUES (?, ?, ?)",
            (svc_name, resource_name, svc_description),
        )


def main(argv):
    try:
        dbname = argv[1]
    except IndexError:
        dbname = "resources.sqlite"

    db = sqlite3.connect(dbname)

    create_tables_and_views(db)

    # Inefficient but the gridtype is a characteristic of the RG, not the
    # resource, so the XML queries would have been more annoying
    prod_tree = get_tree("gridtype=on&gridtype_1=on")
    itb_tree = get_tree("gridtype=on&gridtype_2=on")

    cursor = db.cursor()
    for tree, prod in [(prod_tree, True), (itb_tree, False)]:
        for resourcegroup in tree.findall("./ResourceGroup"):
            resources = get_resources_with_fqdns_and_services(resourcegroup)
            if not resources:  # skip RGs with no resources
                continue

            rg_dict = parse_and_store_resourcegroup(
                cursor,
                resourcegroup
            )
            resourcegroup_name = rg_dict["name"]
            country = rg_dict["country"]

            for res, fqdn, services in resources:
                resource_name = parse_and_store_resource(
                    cursor,
                    fqdn,
                    prod,
                    res,
                    resourcegroup_name,
                    country
                )
                parse_and_store_services(cursor, resource_name, services)

    db.commit()


if __name__ == "__main__":
    main(sys.argv)
