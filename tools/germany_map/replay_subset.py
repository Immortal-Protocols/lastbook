"""Write a dependency-complete subset for a targeted Lastbook OSM replay."""


def write_replay_subset(source, destination, tag_matches, boundary_id=None, *, prefilter=None):
    """Select tagged objects and one exact boundary, retaining referenced tags.

    A native prefilter may narrow the scan. It must admit every seed and the
    selected boundary relation. The caller verifies parity against Lastbook's
    full build before using the replay.
    """
    import osmium

    objects = osmium.FileProcessor(source)
    if prefilter is not None:
        objects.with_filter(prefilter)
    with osmium.BackReferenceWriter(destination, source, remove_tags=False) as output:
        for item in objects:
            if tag_matches(item.tags) or (item.is_relation() and item.id == boundary_id):
                output.add(item)
