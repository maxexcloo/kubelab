map(
  . as $route |
  # Hostnames behind an Excloo ID Access application need the monitoring
  # service token; bypass applications list paths.
  .cloudflareAccess = any(
    $resources[];
    .kind == "CloudflareAccessApplication" and
    .cluster == $route.cluster and
    (.spec.paths // [] | length) == 0 and
    .spec.hostname == (try ($route.monitor | capture("^https://(?<host>[^/:]+)").host) catch "")
  )
) |
sort_by(.cluster // "", .group, .name, .source)
