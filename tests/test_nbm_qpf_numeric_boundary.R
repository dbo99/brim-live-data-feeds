#!/usr/bin/env Rscript
# Exercise only the numeric helper. No forecast, reprojection or producer run.
source("scripts/nbm_qpf_helpers.R")
cat(R.version.string, "\n")
stopifnot(.Machine$double.digits == 53L, QPF_NUMERIC_SCALE == 0.001,
          QPF_NUMERIC_OFFSET == 0, QPF_NUMERIC_NODATA == 65535L)
grid <- function(inches) {
  x <- matrix(NA_real_, nrow = QPF_IMAGE_HEIGHT, ncol = QPF_IMAGE_WIDTH)
  x[1, seq_along(inches)] <- inches * 25.4
  x
}
refused <- function(x, expected) {
  failure <- tryCatch(qpf_numeric_raw(x), validation_failed = identity)
  stopifnot(inherits(failure, "validation_failed"),
            grepl(expected, conditionMessage(failure), fixed = TRUE))
  conditionMessage(failure)
}

# At the power of two 1/16, the previous and next binary64 spacings differ.
# Round-trip through the actual input unit before checking the neighbours.
below <- 1/16 - 2^-57
above <- 1/16 + 2^-56
x <- grid(c(0, below, above, 65.534, NA, NaN, Inf, -Inf))
stopifnot(identical(x[1, 2:3] / 25.4, c(below, above)))
x[2, 1] <- 25.4
encoded <- qpf_numeric_raw(x)
stopifnot(identical(encoded$stored[1:8], c(0L, 62L, 63L, 65534L, rep(65535L, 4))),
          encoded$stored[QPF_IMAGE_WIDTH + 1L] == 1000L,
          encoded$finite_count == 5, encoded$nodata_count == length(x) - 5,
          encoded$maximum_quantization_error_in < 0.0005)
target <- tempfile(fileext = ".u16le.gz")
stats <- qpf_write_numeric(x, target)
stopifnot(stats$uncompressed_bytes == 1055520L,
          identical(qpf_read_numeric(target), encoded$stored),
          identical(as.integer(encoded$payload[7:10]), c(254L, 255L, 255L, 255L)))
cat("accepted payload SHA-256", qpf_sha256_raw(encoded$payload), "\n")

# The tie at 62.5 rounds down. The tie at 437.5 rounds up.
ties <- grid(c(1/16, 7/16, 0.0005))
stopifnot(identical(ties[1, 1:2] / 25.4, c(1/16, 7/16)))
tie_result <- qpf_numeric_raw(ties)
stopifnot(identical(tie_result$stored[1:3], c(62L, 438L, 1L)))
cat(sprintf("decoded binary64 max error %.17g inch, mathematical limit 1/2000 inch\n",
            tie_result$maximum_quantization_error_in))
invisible(refused(grid(-0.001), "cannot be negative"))
invisible(refused(grid(65.535), "overflow"))
invisible(refused(grid(.Machine$double.xmax / 32), "overflow"))
invisible(refused(x[-1, ], "dimensions"))
stopifnot(all(qpf_numeric_raw(grid(NA_real_))$stored == 65535L))
cat("PASS: neighbours, ties, zero, range, nonfinite, overflow, row order and gzip round trip\n")

# The optional test-only oracle reads the actual inch bits and gzip bytes.
args <- commandArgs(trailingOnly = TRUE)
if (length(args)) {
  stopifnot(length(args) == 1L)
  path <- function(file) file.path(args[1], file)
  mm <- readBin(path("inputs"), "double", n = length(x), endian = "little")
  y <- matrix(c(mm, rep(NA_real_, length(x) - length(mm))),
              nrow = QPF_IMAGE_HEIGHT, byrow = TRUE)
  writeBin(as.vector(t(y / 25.4))[seq_along(mm)], path("inches"), endian = "little")
  invisible(qpf_write_numeric(y, path("codes.gz")))
  for (bad in readBin(path("overflow"), "double", n = 10L, endian = "little")) {
    y[1, 1] <- bad
    invisible(refused(y, "overflow"))
  }
}
