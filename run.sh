#!/bin/bash

scraper_download_path="https://github.com/gosom/google-maps-scraper"

if ! [ -f ./google_maps_scraper ]; then
    echo "google-map-scraper binary doesn't exist please download it from $scraper_download_path"
    exit 1
fi

if ! [ -f ./.env ]; then
    echo -e "env file doesn't exists please create one with\nCOUNTRY=?\nCITY=?\nvariables"
    exit 1
fi

python3 main.py
