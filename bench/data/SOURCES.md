# Forecast benchmark data sources

Files are downloaded by `bench/fetch_forecast_data.py` into this folder (gitignored, not redistributed).

| File | What | Shape | Downloaded from |
| --- | --- | --- | --- |
| `metr-la.h5` | METR-LA: speed (mph), 207 loop detectors, Los Angeles highways, 2012-03-01 to 2012-06-27, 5-min steps | 34272 x 207 | https://huggingface.co/datasets/jimmygao3218/METRLA (commit ec9772c0e8dd48b3470a6381dff1888257a9ffe4, file `metr-la.h5`) |
| `pems-bay.h5` | PEMS-BAY: speed (mph), 325 sensors, Bay Area, 2017-01-01 to 2017-06-30, 5-min steps | 52116 x 325 | https://huggingface.co/datasets/jimmygao3218/PEMSBAY (commit c858397fb381d82c3d55ad0a81beb51a9bb9bdaa, file `PEMS-BAY.h5`) |

SHA-256 values are in `fetch_forecast_data.py`.

## Provenance and licence

- Original release: the DCRNN repository, https://github.com/liyaguang/DCRNN (MIT licence for the code). The data files are linked there from Google Drive / Baidu; Google Drive was not reachable from our environment, so we used the Hugging Face mirror above. The mirror's dataset card says `cc-by-4.0` and gives no further provenance. We checked that shapes and time ranges match the standard files, not that the bytes equal the Google Drive originals.
- Underlying data: METR-LA is from Los Angeles County highway loop detectors (Jagadish et al., 2014, "Big data and its technical challenges", CACM 57(7)); PEMS-BAY is from Caltrans PeMS (https://pems.dot.ca.gov).
- Cite when using results: Y. Li, R. Yu, C. Shahabi, Y. Liu, "Diffusion Convolutional Recurrent Neural Network: Data-Driven Traffic Forecasting", ICLR 2018, arXiv:1707.01926.
- Published baseline numbers in `data/results/forecast_public.md` are copied from Table 1 of that paper (arXiv v3, 22 Feb 2018), which we read directly.
