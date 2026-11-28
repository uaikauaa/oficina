package com.oficinagestao.migrations;

import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.MigrationInfo;
import org.flywaydb.core.api.output.ValidateResult;

import java.net.URI;
import java.util.Locale;
import java.util.Set;

/** Dedicated migration process. Never starts the application or accepts destructive Flyway commands. */
public final class MigrationMain {
    private MigrationMain() { }

    public static void main(String[] args) {
        if (args.length != 1 || !(args[0].equals("info") || args[0].equals("validate") || args[0].equals("migrate"))) {
            System.err.println("Expected exactly one command: info, validate or migrate");
            System.exit(2);
        }
        try {
            String url = required("MIGRATION_DB_URL");
            String user = required("MIGRATION_DB_USERNAME");
            String password = required("MIGRATION_DB_PASSWORD");
            if ("true".equalsIgnoreCase(System.getenv("MIGRATION_SYNTHETIC_TEST"))) {
                requireSyntheticDestination(url);
            } else {
                requireVerifiedTls(url);
            }
            Flyway flyway = Flyway.configure()
                    .dataSource(url, user, password)
                    .locations("classpath:db/migration")
                    .baselineOnMigrate(false)
                    .cleanDisabled(true)
                    .validateOnMigrate(true)
                    .load();
            switch (args[0]) {
                case "migrate" -> {
                    verifyHistory(flyway, true);
                    flyway.migrate();
                    verifyHistory(flyway, false);
                    System.out.println("Migration completed");
                }
                case "validate" -> {
                    ValidateResult result = flyway.validateWithResult();
                    if (!result.validationSuccessful) throw new IllegalStateException("Migration validation failed");
                    verifyHistory(flyway, false);
                    System.out.println("Migration validation completed");
                }
                case "info" -> {
                    for (MigrationInfo migration : flyway.info().all()) {
                        System.out.println(migration.getVersion() + " " + migration.getState() + " checksum=" + migration.getChecksum());
                    }
                }
                default -> throw new IllegalStateException("Unexpected command");
            }
        } catch (Exception e) {
            System.err.println("Migration command failed: " + e.getClass().getSimpleName());
            System.exit(1);
        }
    }

    private static void verifyHistory(Flyway flyway, boolean allowPending) {
        MigrationInfo appliedBaseline = null;
        boolean hasApplied = false;
        for (MigrationInfo migration : flyway.info().all()) {
            String state = migration.getState().name();
            if (!Set.of("SUCCESS", "BASELINE", "BASELINE_IGNORED", "BELOW_BASELINE").contains(state)
                    && !(allowPending && state.equals("PENDING")))
                throw new IllegalStateException("Incompatible migration state: " + state);
            if (state.equals("SUCCESS") || state.equals("BASELINE")) hasApplied = true;
            if (state.equals("BASELINE")) appliedBaseline = migration;
        }
        if (!allowPending && !hasApplied) throw new IllegalStateException("No applied migration history");
        // B24 is immutable. Flyway reports the V24 migration as BASELINE_IGNORED,
        // so its checksum cannot be used to check the applied SQL baseline.
        if (appliedBaseline != null && (!"24".equals(appliedBaseline.getVersion().getVersion())
                || !"B24__neutral_initial_schema.sql".equals(appliedBaseline.getScript())
                || !"SQL_BASELINE".equals(appliedBaseline.getType().name())
                || !Integer.valueOf(-213807386).equals(appliedBaseline.getChecksum())))
            throw new IllegalStateException("Baseline differs from packaged B24");
    }

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) throw new IllegalArgumentException("Missing " + name);
        return value;
    }

    static URI databaseUri(String url) {
        if (!url.startsWith("jdbc:postgresql://")) throw new IllegalArgumentException("PostgreSQL JDBC URL required");
        URI uri = URI.create(url.substring("jdbc:".length()));
        if (uri.getHost() == null || uri.getHost().isBlank()) throw new IllegalArgumentException("PostgreSQL hostname required");
        if (uri.getUserInfo() != null) throw new IllegalArgumentException("Credentials must be supplied separately");
        if (uri.getRawQuery() != null && java.util.Arrays.stream(uri.getRawQuery().split("&"))
                .map(part -> part.split("=", 2)[0].toLowerCase(Locale.ROOT))
                .anyMatch(part -> part.equals("user") || part.equals("password") || part.equals("pgpassword"))) {
            throw new IllegalArgumentException("Credentials must be supplied separately");
        }
        return uri;
    }

    static void requireSyntheticDestination(String url) {
        URI uri = databaseUri(url);
        String host = uri.getHost();
        if (!(host.equals("localhost") || host.equals("127.0.0.1") || host.matches("oficina-test-pg-[a-z0-9]+"))
                || !uri.getPath().matches("/oficina_test_[a-zA-Z0-9_]+")
                || uri.getRawQuery() != null || uri.getRawFragment() != null) {
            throw new IllegalArgumentException("Synthetic mode requires an identified test database");
        }
    }

    static void requireVerifiedTls(String url) {
        URI uri = databaseUri(url);
        String query = uri.getRawQuery();
        if (uri.getRawFragment() != null || query == null || query.isEmpty()) {
            throw new IllegalArgumentException("TLS verify-full required");
        }
        boolean mode = false;
        boolean factory = false;
        for (String part : query.split("&", -1)) {
            if (part.equals("sslmode=verify-full") && !mode) mode = true;
            else if (part.equals("sslfactory=org.postgresql.ssl.DefaultJavaSSLFactory") && !factory) factory = true;
            else throw new IllegalArgumentException("Unsupported PostgreSQL connection parameter");
        }
        if (!mode) throw new IllegalArgumentException("TLS verify-full required");
    }
}
