#!/bin/bash

# Uses the absolute path to conda's python3, not bare "python3" -- cron runs
# jobs with a minimal PATH that doesn't include miniconda3, so "python3"
# would silently resolve to the system Python (which lacks requests/dotenv).
PYTHON3="/Users/dyap/miniconda3/bin/python3"

dir="/Users/dyap/scripts/sequencing-dashboard/scripts"
cd $dir

$PYTHON3 $dir/atlas_dashboard.py
scp $dir"/dashboard.html" dyap@racknerd.myseqtools.com:/var/www/dashboard/
