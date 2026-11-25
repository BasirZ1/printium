def paper_size(width, height):
    dimensions = sorted((width, height))
    for name, expected in (("A4", (210, 297)), ("A5", (148, 210))):
        if all(abs(actual - wanted) <= 1 for actual, wanted in zip(dimensions, expected)):
            return name
    return "Custom"


def paper_ready(settings, job):
    printer = settings.get("labelPrinter" if job["kind"] == "labels" else "invoicePrinter", "")
    required = paper_size(job["widthMm"], job["heightMm"])
    return required in ("A4", "A5") and settings.get("loadedPaper", {}).get(printer) == required
