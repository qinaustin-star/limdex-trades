import os

def main():
    # Make sure we're looking in the same folder as the script itself
    script_dir = os.path.dirname(os.path.abspath(__file__))
    input_file = os.path.join(script_dir, "input.txt")
    output_file = os.path.join(script_dir, "output.txt")

    if not os.path.exists(input_file):
        print(f"Error: Could not find {input_file}")
        return

    with open(input_file, "r", encoding="utf-8") as f:
        lines = f.readlines()

    ids = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        
        # Extract the ID from the end of the URL
        item_id = line.rstrip('/').split('/')[-1]
        ids.append(item_id)

    # Join with commas and write to output
    result = ", ".join(ids)
    
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(result)
        
    print(f"Successfully extracted {len(ids)} IDs and saved to {output_file}")

if __name__ == "__main__":
    main()
