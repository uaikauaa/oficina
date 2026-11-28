package com.oficinagestao.config;

import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.springframework.boot.flyway.autoconfigure.FlywayMigrationStrategy;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.core.env.SystemEnvironmentPropertySource;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

class FlywayConfigTest {

    @Test
    void startupStrategyMigratesWithoutAutomaticRepair() {
        Flyway flyway = mock(Flyway.class);
        FlywayMigrationStrategy strategy = new FlywayConfig().flywayMigrationStrategy();

        strategy.migrate(flyway);

        verify(flyway).migrate();
        verify(flyway, never()).repair();
    }

    @Test
    void cloudRejectsUnsafeConfigurationBeforeAnyMigration() {
        MockEnvironment environment = new MockEnvironment();
        environment.setActiveProfiles("prod", "cloud");
        environment.setProperty("spring.flyway.enabled", "false");
        FlywayConfig config = new FlywayConfig();
        ReflectionTestUtils.setField(config, "environment", environment);
        Flyway flyway = mock(Flyway.class);

        assertThrows(IllegalStateException.class, config::validateCloudConfigurationBeforeStartup);
        assertThrows(IllegalStateException.class, () -> config.flywayMigrationStrategy().migrate(flyway));
        verify(flyway, never()).migrate();
        verify(flyway, never()).repair();
    }

    @Test
    void cloudAcceptsOnlyVerifiedTlsParameters() {
        String base = "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full";
        MockEnvironment environment = validCloudEnvironment(base);
        FlywayConfig config = new FlywayConfig();
        ReflectionTestUtils.setField(config, "environment", environment);
        assertDoesNotThrow(config::validateCloudConfigurationBeforeStartup);
        environment.setProperty("spring.datasource.url", base + "&sslfactory=org.postgresql.ssl.DefaultJavaSSLFactory");
        assertDoesNotThrow(config::validateCloudConfigurationBeforeStartup);
        for (String suffix : new String[] {
                "&sslmode=disable", "&%73slmode=disable", "&ssl=on", "&service=other",
                "&sslfactory=org.postgresql.ssl.NonValidatingFactory", "&sslhostnameverifier=unsafe.Verifier",
                "&sslrootcert=/tmp/other.crt", "&channelBinding=disable", "&password=hidden", "&"
        }) {
            environment.setProperty("spring.datasource.url", base + suffix);
            assertThrows(IllegalStateException.class, config::validateCloudConfigurationBeforeStartup);
        }
        environment.setProperty("spring.datasource.url", base + "#fragment");
        assertThrows(IllegalStateException.class, config::validateCloudConfigurationBeforeStartup);
    }

    @Test
    void cloudRejectsDataSourceOverrides() {
        for (String property : new String[] {
                "spring.datasource.hikari.jdbc-url", "spring.datasource.hikari.data-source-class-name",
                "spring.datasource.hikari.driver-class-name", "spring.datasource.type",
                "spring.datasource.hikari.data-source-properties.sslmode"
        }) {
            MockEnvironment environment = validCloudEnvironment(
                    "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full");
            environment.setProperty(property, "disable");
            FlywayConfig config = new FlywayConfig();
            ReflectionTestUtils.setField(config, "environment", environment);
            assertThrows(IllegalStateException.class, config::validateCloudConfigurationBeforeStartup);
        }
        MockEnvironment environment = validCloudEnvironment(
                "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full");
        environment.getPropertySources().addFirst(new SystemEnvironmentPropertySource("synthetic-overrides",
                Map.of("SPRING_DATASOURCE_HIKARI_JDBC_URL", "jdbc:postgresql://other.example.invalid/db?sslmode=disable")));
        FlywayConfig config = new FlywayConfig();
        ReflectionTestUtils.setField(config, "environment", environment);
        assertThrows(IllegalStateException.class, config::validateCloudConfigurationBeforeStartup);
    }

    private static MockEnvironment validCloudEnvironment(String url) {
        MockEnvironment environment = new MockEnvironment();
        environment.setActiveProfiles("prod", "cloud");
        environment.setProperty("spring.flyway.enabled", "true");
        environment.setProperty("spring.flyway.baseline-on-migrate", "false");
        environment.setProperty("spring.flyway.clean-disabled", "true");
        environment.setProperty("spring.flyway.validate-on-migrate", "true");
        environment.setProperty("spring.flyway.locations", "classpath:db/migration");
        environment.setProperty("spring.jpa.hibernate.ddl-auto", "validate");
        environment.setProperty("spring.datasource.url", url);
        return environment;
    }
}
