package com.oficinagestao.config;

import com.oficinagestao.security.PasswordPolicyValidator;
import org.flywaydb.core.Flyway;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

import java.net.URI;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Arrays;
import java.util.Locale;

/** Explicit one-shot account provisioning. Does not start Spring, HTTP, schedulers or SMTP. */
public final class AdminProvisionMain {
    private AdminProvisionMain() { }

    public static void main(String[] args) {
        if (args.length != 0) {
            System.err.println("No command-line arguments accepted");
            System.exit(2);
        }
        try {
            if (!"true".equals(required("ADMIN_PROVISION_REQUESTED")))
                throw new IllegalArgumentException("Explicit provisioning request required");
            String url = required("DB_URL");
            String user = required("DB_USERNAME");
            String password = required("DB_PASSWORD");
            validateDestination(url);
            String name = required("INITIAL_ADMIN_NAME").trim();
            String email = required("INITIAL_ADMIN_EMAIL").trim().toLowerCase(Locale.ROOT);
            String initialPassword = required("INITIAL_ADMIN_PASSWORD");
            if (name.length() > 100 || email.length() > 150 || !email.matches("^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$"))
                throw new IllegalArgumentException("Invalid administrator identity");
            PasswordPolicyValidator.validar(initialPassword);
            var flyway = Flyway.configure().dataSource(url, user, password)
                    .locations("classpath:db/migration")
                    .baselineOnMigrate(false).cleanDisabled(true).load();
            if (!flyway.validateWithResult().validationSuccessful
                    || flyway.info().current() == null
                    || !"24".equals(flyway.info().current().getVersion().getVersion()))
                throw new IllegalStateException("A validated B24 schema is required");
            boolean validBaseline = false;
            for (var migration : flyway.info().all()) {
                String state = migration.getState().name();
                if (!java.util.Set.of("BASELINE", "BASELINE_IGNORED", "BELOW_BASELINE").contains(state))
                    throw new IllegalStateException("Incompatible administrator schema history");
                if (state.equals("BASELINE")) {
                    validBaseline = "24".equals(migration.getVersion().getVersion())
                            && "B24__neutral_initial_schema.sql".equals(migration.getScript())
                            && "SQL_BASELINE".equals(migration.getType().name())
                            && Integer.valueOf(-213807386).equals(migration.getChecksum());
                }
            }
            if (!validBaseline) throw new IllegalStateException("B24 baseline required for first administrator");
            provision(url, user, password, name, email, initialPassword);
        } catch (Exception e) {
            System.err.println("Administrator provisioning failed: " + e.getClass().getSimpleName());
            System.exit(1);
        }
    }

    private static void provision(String url, String user, String password, String name, String email,
                                  String initialPassword) throws SQLException {
        BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
        try (Connection connection = DriverManager.getConnection(url, user, password)) {
            connection.setAutoCommit(false);
            try {
                try (var lock = connection.createStatement()) {
                    lock.execute("LOCK TABLE usuarios IN EXCLUSIVE MODE");
                }
                long roleId;
                try (PreparedStatement statement = connection.prepareStatement("SELECT id FROM roles WHERE nome='ROLE_ADMIN'")) {
                    try (ResultSet roles = statement.executeQuery()) {
                        if (!roles.next()) throw new IllegalStateException("ROLE_ADMIN missing");
                        roleId = roles.getLong(1);
                        if (roles.next()) throw new IllegalStateException("Duplicate ROLE_ADMIN");
                    }
                }
                long userId = -1;
                String storedEmail = null;
                String storedHash = null;
                boolean active = false;
                try (var statement = connection.createStatement();
                     ResultSet users = statement.executeQuery("SELECT id,email,senha,ativo FROM usuarios")) {
                    if (users.next()) {
                        userId = users.getLong(1);
                        storedEmail = users.getString(2);
                        storedHash = users.getString(3);
                        active = users.getBoolean(4);
                        if (users.next()) throw new IllegalStateException("Existing users require administrative review");
                    }
                }
                if (userId != -1) {
                    if (!active || !email.equals(storedEmail) || !encoder.matches(initialPassword, storedHash)
                            || !hasRole(connection, userId, roleId))
                        throw new IllegalStateException("Existing account differs from requested administrator");
                    connection.commit();
                    System.out.println("Existing administrator verified; no account created");
                    return;
                }
                try (PreparedStatement statement = connection.prepareStatement(
                        "INSERT INTO usuarios (nome,email,senha,ativo,token_version) VALUES (?,?,?,true,0) RETURNING id")) {
                    statement.setString(1, name);
                    statement.setString(2, email);
                    statement.setString(3, encoder.encode(initialPassword));
                    try (ResultSet inserted = statement.executeQuery()) {
                        if (!inserted.next()) throw new IllegalStateException("Administrator was not inserted");
                        userId = inserted.getLong(1);
                    }
                }
                try (PreparedStatement statement = connection.prepareStatement(
                        "INSERT INTO usuario_roles (usuario_id,role_id) VALUES (?,?)")) {
                    statement.setLong(1, userId);
                    statement.setLong(2, roleId);
                    if (statement.executeUpdate() != 1) throw new IllegalStateException("ROLE_ADMIN was not assigned");
                }
                connection.commit();
                System.out.println("Administrator created with ROLE_ADMIN");
            } catch (Exception e) {
                connection.rollback();
                throw e;
            }
        }
    }

    private static boolean hasRole(Connection connection, long userId, long roleId) throws SQLException {
        try (PreparedStatement statement = connection.prepareStatement(
                "SELECT count(*) FROM usuario_roles WHERE usuario_id=? AND role_id=?")) {
            statement.setLong(1, userId);
            statement.setLong(2, roleId);
            try (ResultSet result = statement.executeQuery()) {
                result.next();
                return result.getLong(1) == 1;
            }
        }
    }

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) throw new IllegalArgumentException("Missing " + name);
        return value;
    }

    static void validateDestination(String url) {
        if (!url.startsWith("jdbc:postgresql://")) throw new IllegalArgumentException("PostgreSQL URL required");
        URI uri = URI.create(url.substring(5));
        if (uri.getHost() == null || uri.getUserInfo() != null) throw new IllegalArgumentException("Invalid PostgreSQL host");
        if (uri.getRawQuery() != null && Arrays.stream(uri.getRawQuery().split("&"))
                .map(part -> part.split("=", 2)[0].toLowerCase(Locale.ROOT))
                .anyMatch(part -> part.equals("user") || part.equals("password") || part.equals("pgpassword")))
            throw new IllegalArgumentException("Credentials must be supplied separately");
        if ("true".equalsIgnoreCase(System.getenv("ADMIN_SYNTHETIC_TEST"))) {
            if (!uri.getHost().matches("oficina-test-pg-[a-z0-9]+")
                    || !uri.getPath().matches("/oficina_test_[a-zA-Z0-9_]+")
                    || uri.getRawQuery() != null || uri.getRawFragment() != null)
                throw new IllegalArgumentException("Synthetic provisioning requires isolated test database");
            return;
        }
        String query = uri.getRawQuery();
        if (uri.getRawFragment() != null || query == null || query.isEmpty())
            throw new IllegalArgumentException("TLS verify-full required");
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
