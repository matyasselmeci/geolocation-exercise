# geolocation-exercise

Scripts for the OSG School "where is my glidein" exercise.
Includes scripts to generate the locations table, and a script to
use the locations table and the environment to figure out where a Glidein
is running.

## Requirements

For generating the table (make_locations.py):

* Python 3.9+
* Condor command-line tools

For the locations script (where-is-my-glidein.sh):

* grep, awk

## Scripts

* make_locations.py: Creates a table, `locations.tsv`, containing the
  `GLIDEIN_ResourceName`, `Latitude`, and `Longitude` as combined from the
  OSPool Glidein Factory entries (for factory pilots), OSPool collector
  (for container pilots), and Topology (latitude/longitude).

* where-is-my-glidein.sh: The script to look up latitude/longitude based
  on `GLIDEIN_ResourceName` in the environment and the `locations.tsv` file.

* resources_db.py: Gets resource information from Topology.
  Used by make_locations.py, but can be run stand-alone.

* sites_table.py: Gets GLIDEIN_ResourceName and GLIDEIN_Site from the
  OSPool Factory and collector.  Used by make_locations.py, but can be run
  stand_alone.

## Generating the locations table

1. Clone the repo on a machine that has the requirements available and is
   not firewalled off from the factory or the collector.

   It is safe to run this on an OSPool AP.

2. Run `make_locations.py`.
   It will create the following files:
   - resources.sqlite: Resource data (including latitude/longitude) downloaded
     from Topology.
   - sites.sqlite: GLIDEIN_ResourceName and GLIDEIN_Site obtained from the
     factory and collector.
   - locations.tsv: The locations file for use with `where-is-my-glidein.sh`. 


Note: if `resources.sqlite` or `sites.sqlite` already exist, they will be
re-used instead of making queries.  For the freshest data, delete those files
before running `make_locations.py`.

## Getting your location

1. Ensure `GLIDEIN_ResourceName` is set in the environment and `locations.tsv`
   is in the current directory.

2. Run `where-is-my-glidein.sh`.
