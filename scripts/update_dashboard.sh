#!/bin/bash

dir="/Users/dyap/scripts/sequencing-dashboard/scripts"
cd $dir

python3 $dir/atlas_dashboard.py
scp $dir"/dashboard.html" dyap@racknerd.myseqtools.com:/var/www/dashboard/index.html

