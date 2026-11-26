// Node 20 polyfill for Map.groupBy (required by vitest 5 reporter)
// Map.groupBy is a Node 22+ static method.
(function () {
  if (typeof Map === 'undefined' || Map.groupBy) return;
  Map.groupBy = function groupBy(iterable, keySelector) {
    const map = new Map();
    if (iterable == null) return map;
    for (const item of iterable) {
      const key = keySelector(item);
      const bucket = map.get(key);
      if (bucket === undefined) {
        map.set(key, [item]);
      } else {
        bucket.push(item);
      }
    }
    return map;
  };
})();
