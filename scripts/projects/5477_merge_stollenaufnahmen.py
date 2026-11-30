# %%
from jaeckpy.pdf import merge_pdfs_from_folder

path = r"\\jaeckli.local\dfsib\jaeckli$\Mitarbeiter\Proj\CH\SZ\Einsiedeln\250882 Stauanlage Sihlsee, Dotieranlage\3 Untersuchungen\Stollenaufnahmen"

# Basic usage
merge_pdfs_from_folder(path)

# Custom output path
merge_pdfs_from_folder(path, "250882_Stollenaufnahmen.pdf")

# # Suppress printed output
# output = merge_pdfs_from_folder(path, "combined.pdf", verbose=False)
# print(f"Done: {output}")  # returns the Path of the saved file