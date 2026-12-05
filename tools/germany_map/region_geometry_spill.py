"""Disk-backed geometry storage for the pinned Lastbook region builder."""

import pickle
import tempfile


class FeatureSpool:
    def __init__(self, resources, scratch, ranks):
        self.ranks = ranks
        self.streams = {
            rank: resources.enter_context(tempfile.TemporaryFile(dir=scratch))
            for rank in set(ranks.values())
        }
        self.counts = dict.fromkeys(self.streams, 0)

    def append(self, feature):
        rank = self.ranks[feature[0]]
        pickle.dump(feature, self.streams[rank], protocol=pickle.HIGHEST_PROTOCOL)
        self.counts[rank] += 1

    def __len__(self):
        return sum(self.counts.values())

    def in_layer_order(self):
        # Multiple layers share a rank. Keeping one stream per rank preserves
        # the stable ordering that assigns feature IDs in the upstream writer.
        for rank, stream in sorted(self.streams.items()):
            stream.seek(0)
            for _ in range(self.counts[rank]):
                yield pickle.load(stream)


def configure_spill(geometry, scratch, resources):
    """Use the pinned builder's parser and writer with bounded feature storage."""
    index_path = scratch / 'node-locations.idx'
    if ',' in str(index_path):
        raise ValueError('disk-backed geometry requires a scratch path without commas')
    index_name = 'sparse_file_array'
    if index_name not in geometry.osmium.index.map_types():
        raise ValueError(f'this osmium installation does not support {index_name}')

    features = FeatureSpool(resources, scratch, geometry.LAYER_ORDER)
    upstream_region = geometry.Region
    upstream_writer = geometry.write_map

    class DiskRegion(upstream_region):
        def __init__(self, box, prefer, boundary=None):
            super().__init__(box, prefer, boundary)
            self.feats = features

        def apply_file(self, filename, *, locations, idx):
            super().apply_file(filename, locations=locations, idx=f'{index_name},{index_path}')

    def sorted_features(rows, *, key=None, reverse=False):
        if rows is features:
            return features.in_layer_order()
        return sorted(rows, key=key, reverse=reverse)

    def write_map(*args, **kwargs):
        # The pinned writer calls sorted(h.feats, key=layer_rank) once. Keep
        # its geometry encoding, row insertion, and coastline code intact.
        geometry.sorted = sorted_features
        try:
            return upstream_writer(*args, **kwargs)
        finally:
            del geometry.sorted

    geometry.Region = DiskRegion
    geometry.write_map = write_map
