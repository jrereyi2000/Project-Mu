"""
Tuning against real NFL seasons (docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md §2.4).

  targets.py   real per-season targets from nflverse (2015-2025): leaders, percentiles, league and team totals,
               averaged across seasons with the min and max as the band -> data/tuning/targets_2015_2025.json
  compare.py   the same shapes from a pc_save_reader snapshot's season, scored against the targets' bands
  tuning_ledger.py  the P6-03 change-control record (one row per constant and version, a frozen version immutable;
               plus the P6-05 freeze declaration); the CLI is tools/tuning_ledger.py
"""
