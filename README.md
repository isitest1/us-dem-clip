# us-dem-clip

Temporary helper. Clips the public NOAA CUDEM 1/9 arc-second topobathy tiles
(`s3://noaa-nos-coastal-lidar-pds/dem/NCEI_ninth_Topobathy_2014_8483/`) into 1° × 1° blocks,
keeping only water (land above +3 m NAVD88 set to nodata). Results are kept as short-lived
workflow artifacts (1 day, deleted as soon as they are downloaded). Only public data is read; there are no secrets here.

Data: NOAA NCEI Continuously Updated Digital Elevation Model (CUDEM). Not for navigation.

This repository will be deleted when the work is done.
