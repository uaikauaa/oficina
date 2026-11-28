package com.oficinagestao.config;

import jakarta.annotation.PostConstruct;
import org.springframework.boot.flyway.autoconfigure.FlywayMigrationStrategy;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.context.properties.bind.Bindable;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.flywaydb.core.api.MigrationInfo;

import java.net.URI;
import java.util.Arrays;
import java.util.Set;

@Configuration
public class FlywayConfig {

    @Autowired
    private Environment environment;

    @PostConstruct
    public void validateCloudConfigurationBeforeStartup() {
        if (environment != null && environment.acceptsProfiles(Profiles.of("cloud"))) requireCloudConfiguration();
    }

    @Bean
    public FlywayMigrationStrategy flywayMigrationStrategy() {
        // Spring Boot executa esta estrategia uma unica vez durante o startup.
        // Repair altera o historico de migrations e deve permanecer uma operacao
        // administrativa explicita, nunca automatica na inicializacao.
        if (environment == null || !environment.acceptsProfiles(Profiles.of("cloud"))) return flyway -> flyway.migrate();
        return flyway -> {
            requireCloudConfiguration();
            var validation = flyway.validateWithResult();
            if (!validation.validationSuccessful) throw new IllegalStateException("Cloud schema validation failed");
            MigrationInfo[] migrations = flyway.info().all();
            MigrationInfo appliedBaseline = null;
            if (migrations.length == 0 || Arrays.stream(migrations).noneMatch(info ->
                    Set.of("SUCCESS", "BASELINE", "BASELINE_IGNORED").contains(info.getState().name()))) {
                throw new IllegalStateException("Cloud schema has no applied migration history");
            }
            for (MigrationInfo migration : migrations) {
                String state = migration.getState().name();
                if (!Set.of("SUCCESS", "BASELINE", "BASELINE_IGNORED", "BELOW_BASELINE").contains(state)) {
                    throw new IllegalStateException("Cloud schema contains incompatible migration state: " + state);
                }
                if (state.equals("BASELINE")) appliedBaseline = migration;
            }
            // B24 is immutable. BASELINE_IGNORED refers to V24, not B24.
            if (appliedBaseline != null && (!"24".equals(appliedBaseline.getVersion().getVersion())
                    || !"B24__neutral_initial_schema.sql".equals(appliedBaseline.getScript())
                    || !"SQL_BASELINE".equals(appliedBaseline.getType().name())
                    || !Integer.valueOf(-213807386).equals(appliedBaseline.getChecksum())))
                throw new IllegalStateException("Cloud baseline differs from packaged B24");
        };
    }

    private void requireCloudConfiguration() {
        if (!environment.acceptsProfiles(Profiles.of("prod", "production")))
            throw new IllegalStateException("Cloud profile requires production security profile");
        require("spring.flyway.enabled", "true");
        require("spring.flyway.baseline-on-migrate", "false");
        require("spring.flyway.clean-disabled", "true");
        require("spring.flyway.validate-on-migrate", "true");
        require("spring.flyway.locations", "classpath:db/migration");
        require("spring.jpa.hibernate.ddl-auto", "validate");
        if (environment.getProperty("spring.flyway.ignore-migration-patterns", "").length() > 0
                || environment.getProperty("spring.flyway.target") != null
                || environment.getProperty("spring.flyway.schemas") != null
                || environment.getProperty("spring.flyway.default-schema") != null
                || environment.getProperty("spring.flyway.table") != null
                || environment.getProperty("spring.flyway.url") != null
                || environment.getProperty("spring.flyway.user") != null
                || environment.getProperty("spring.flyway.password") != null
                || environment.getProperty("spring.jpa.properties.hibernate.hbm2ddl.auto") != null
                || "always".equalsIgnoreCase(environment.getProperty("spring.sql.init.mode", "never"))
                || "true".equalsIgnoreCase(environment.getProperty("spring.flyway.out-of-order", "false"))) {
            throw new IllegalStateException("Cloud Flyway validation cannot ignore, target or reorder migrations");
        }
        if (environment.getProperty("spring.datasource.hikari.jdbc-url") != null
                || environment.getProperty("spring.datasource.hikari.data-source-class-name") != null
                || environment.getProperty("spring.datasource.hikari.driver-class-name") != null
                || environment.getProperty("spring.datasource.type") != null
                || Binder.get(environment).bind("spring.datasource.hikari.data-source-properties",
                        Bindable.mapOf(String.class, String.class)).isBound()) {
            throw new IllegalStateException("Cloud DataSource cannot override the verified PostgreSQL URL");
        }
        String url = environment.getProperty("spring.datasource.url", "");
        if (!url.startsWith("jdbc:postgresql://")) throw new IllegalStateException("Cloud PostgreSQL URL required");
        URI uri = URI.create(url.substring(5));
        if (uri.getHost() == null || uri.getUserInfo() != null || uri.getRawFragment() != null
                || uri.getRawQuery() == null || uri.getRawQuery().isEmpty()) {
            throw new IllegalStateException("Cloud PostgreSQL requires TLS verify-full");
        }
        boolean mode = false;
        boolean factory = false;
        for (String part : uri.getRawQuery().split("&", -1)) {
            if (part.equals("sslmode=verify-full") && !mode) mode = true;
            else if (part.equals("sslfactory=org.postgresql.ssl.DefaultJavaSSLFactory") && !factory) factory = true;
            else throw new IllegalStateException("Unsupported cloud PostgreSQL connection parameter");
        }
        if (!mode) throw new IllegalStateException("Cloud PostgreSQL requires TLS verify-full");
    }

    private void require(String property, String expected) {
        if (!expected.equalsIgnoreCase(environment.getProperty(property, "")))
            throw new IllegalStateException("Unsafe cloud configuration: " + property);
    }
}
