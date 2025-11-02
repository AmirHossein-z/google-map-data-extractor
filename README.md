# Google map data extractor

This project users google-maps-scraper-1.8.5 for scraping the google-map as a browser client.[link](https://github.com/gosom/google-maps-scraper)

*for installing project dependencies:*

```python
python3 -m venv venv

source venv/bin/activate

pip install -r requirements.txt
```

*for running the project, just run the following command:*

```bash
bash run.sh
```

## Important note

This script was writen as a hobby project. Scraping google map is an illegal action(for some cases) and running this script for commercial usecase might have bad consequences for you:

> (a) No Scraping. Customer will not export, extract, or otherwise scrape Google Maps Content for use outside the Services. For example, Customer will not: (i) pre-fetch, index, store, reshare, or rehost Google Maps Content outside the services; (ii) bulk download Google Maps tiles, Street View images, geocodes, directions, distance matrix results, roads information, places information, elevation values, and time zone details; (iii) copy and save business names, addresses, or user reviews; or (iv) use Google Maps Content with text-to-speech services.

## Special thanks

google-map-scraper [link](https://github.com/gosom/google-maps-scraper)

## Note

if you change city or country and wants to seperate their data after running the script multiple times, ensure you remove output directory to prevent storing different data at the same place and same file.
