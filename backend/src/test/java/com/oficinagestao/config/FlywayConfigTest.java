package com.oficinagestao.config;

import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.springframework.boot.flyway.autoconfigure.FlywayMigrationStrategy;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertThrows;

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
}
