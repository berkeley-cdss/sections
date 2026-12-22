"""
Import sections or enrollment from a CSV file, for local development. It is not for prod.
It needs no Google credentials, unlike importing a Google Sheet, which also works locally
once you've set them up (see the end of .env.example).
The CSV should have the same columns and rows as the sheet would.
"""

from __future__ import annotations

import csv
import argparse

from server.offering import load_offering
from server.main import app
from server.import_sheet import import_enrollment, import_sections

def main(canvas_course_id: int, import_type, file_path: str):
    with app.app_context():
        load_offering(canvas_course_id)
        with open(file_path, mode='r') as f:
            csvData = csv.reader(f)

            if import_type == "sections":
                import_sections(csvData)
            elif import_type == "enrollment":
                import_enrollment(csvData)

    print("Done importing!")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", required=True, type=str, choices=["sections", "enrollment"])
    parser.add_argument("--file", required=True, type=str)
    parser.add_argument("--course", required=True, type=int, help="Canvas course id, set up first (e.g. via server.seed)")
    
    args = parser.parse_args()
    main(args.course, args.type, args.file)