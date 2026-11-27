from PyInstaller.utils.hooks import collect_data_files


# Development headers and static libraries are not used by the runtime reader.
datas = collect_data_files("pymupdf", excludes=["mupdf-devel/**", "layout/**"])
