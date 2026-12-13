from pathlib import Path
import csv

base_folder = Path.cwd()
input_folder = base_folder / "dbgen_tbl_files"
output_folder = base_folder / "db_csv_files"

# Create output folder if it doesn't exist
output_folder.mkdir(parents=True, exist_ok=True)

# Process all .tbl files
for tbl_file in input_folder.glob("*.tbl"):
    csv_file = output_folder / f"{tbl_file.stem}.csv"

    with open(tbl_file, "r", encoding="utf-8") as infile, \
         open(csv_file, "w", newline="", encoding="utf-8") as outfile:

        writer = csv.writer(outfile)

        for line in infile:
            # Remove newline and trailing "|" character
            line = line.rstrip("\r\n")
            if line.endswith("|"):
                line = line[:-1]

            # Split by "|" and write to CSV
            writer.writerow(line.split("|"))

    print(f"Converted: {tbl_file.name} -> {csv_file.name}")

print("All files converted successfully!")
