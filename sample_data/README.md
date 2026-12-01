# Sample data (simulated)

`airbnb_monthly_reports/` holds 12 **fake** monthly performance reports in the same layout as a
host's real "Monthly report" export (title line, 21 columns, percentages, mostly-blank
year-over-year columns, negative values written as `'-25%`).

They are made by `scripts/make_sample_reports.py` (seed 8). The script never reads real exports:
its ranges were rounded by hand, and every listing, ID (`SW-L001`...), name and number is invented.
No real customer, guest or business data is stored in this repository.
