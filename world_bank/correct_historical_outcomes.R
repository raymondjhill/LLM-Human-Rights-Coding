d <- readRDS("data/cirights_15_outcomes_long.rds")

bad <- d$WBCode == "SSD" &
       d$Outcome == "WOSOC" &
       d$year >= 2005 &
       d$year <= 2010

lag_bad <- d$WBCode == "SSD" &
           d$Outcome == "WOSOC" &
           d$year == 2011

stopifnot(sum(bad) == 6)
stopifnot(sum(lag_bad) == 1)

write.csv(
    d[bad | lag_bad, ],
    "historical_correction_before.csv",
    row.names=FALSE
)

d$Value[bad] <- NA
d$LagOutcome[bad | lag_bad] <- NA

write.csv(
    d[bad | lag_bad, ],
    "historical_correction_after.csv",
    row.names=FALSE
)

saveRDS(d, "data/cirights_15_outcomes_long.rds")

cat("Six historical scores invalidated.\n")
cat("2011 historical lag invalidated.\n")
cat("All other outcome scores unchanged.\n")
