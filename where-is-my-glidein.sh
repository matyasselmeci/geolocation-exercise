#!/bin/sh
#
# This script looks up the location (lat/long) of the glidein based on its
# GLIDEIN_ResourceName, which it either gets from the environment, or the
# machine ad.
#
# This uses a datafile, "locations.tsv", which is a Tab-Separated-Value file
# where the columns are (GLIDEIN_ResourceName, Latitude, Longitude).
#
# Requires: grep, awk


Datafile=${1:-locations.tsv}


fail () {
    ret=$1
    shift
    echo >&2 "$@"
    exit "$ret"
}


set -u


# First, get GLIDEIN_ResourceName
if test -z "${GLIDEIN_ResourceName-}"
then
    # It's not in the environment, get it from the machine ad
    MachineAd=${_CONDOR_MACHINE_AD:-.machine.ad}
    test -f "$MachineAd" || fail 3 "Machine Ad file '$MachineAd' not found"
    GLIDEIN_ResourceName=$(awk -F' = ' '/^GLIDEIN_ResourceName / { print $2 }' "$MachineAd" | tr -d "'\"")
fi
test -n "$GLIDEIN_ResourceName" || fail 4 "Cannot determine GLIDEIN_ResourceName"

test -f "$Datafile" || fail 6 "Data file '$Datafile' not found"

# Look up the resource name in the data file and print just the lat/long.
# Use case-insensitive comparison.
LatLong=$(awk -F'\t' \
              -v GLIDEIN_ResourceName="$GLIDEIN_ResourceName" \
              'tolower($1) == tolower(GLIDEIN_ResourceName) { print $2", "$3; exit }' \
              "$Datafile"
)
test -n "$LatLong" || fail 7 "$GLIDEIN_ResourceName not found in data file"

echo "$LatLong"

exit 0
