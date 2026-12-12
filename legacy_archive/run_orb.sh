#!/bin/bash
cd <repo root>
source .venv/bin/activate
python main.py orb >> logs/orb_$(date +%Y%m%d_%H%M).log 2>&1
