"""
merge_pdfs.py
-------------
Provides a single importable function to find and merge all PDFs
found recursively across subfolders of a given directory.
"""

from pathlib import Path
from pypdf import PdfWriter, PdfReader


def merge_pdfs_from_folder(
    input_folder: str | Path,
    output_file: str | Path = "merged.pdf",
    verbose: bool = True,
) -> Path:
    """
    Recursively find all PDFs in input_folder (across all subfolders)
    and merge them into a single output PDF.

    Args:
        input_folder: Path to the root folder to search.
        output_file:  Path/filename for the merged PDF. Defaults to "merged.pdf"
                      in the current working directory.
        verbose:      If True, prints progress to stdout.

    Returns:
        Path to the merged output file.

    Raises:
        NotADirectoryError: If input_folder does not exist or is not a directory.
        ValueError:         If no PDF files are found.

    Example:
        from merge_pdfs import merge_pdfs_from_folder

        output = merge_pdfs_from_folder("/path/to/reports", "combined.pdf")
        print(f"Saved to {output}")
    """
    root = Path(input_folder).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"'{root}' is not a valid directory.")

    # Find and sort all PDFs by subfolder, then filename
    pdf_files = sorted(root.rglob("*.pdf"), key=lambda p: (p.parent, p.name))

    if not pdf_files:
        raise ValueError(f"No PDF files found under '{root}'.")

    output_path = Path(output_file).resolve()

    if verbose:
        print(f"Found {len(pdf_files)} PDF(s) in '{root}':")

    writer = PdfWriter()
    total_pages = 0
    merged_count = 0

    for pdf_path in pdf_files:
        try:
            reader = PdfReader(str(pdf_path))
            num_pages = len(reader.pages)
            for page in reader.pages:
                writer.add_page(page)
            total_pages += num_pages
            merged_count += 1
            if verbose:
                rel = pdf_path.relative_to(root)
                print(f"  ✓ {rel}  ({num_pages} page{'s' if num_pages != 1 else ''})")
        except Exception as e:
            if verbose:
                print(f"  ✗ Skipping '{pdf_path.name}': {e}")

    with open(output_path, "wb") as f:
        writer.write(f)

    if verbose:
        print(f"\n✅ Merged {merged_count} PDFs ({total_pages} total pages) → {output_path}")

    return output_path