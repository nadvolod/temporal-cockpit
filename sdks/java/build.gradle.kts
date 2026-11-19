plugins {
    java
}

repositories {
    mavenCentral()
}

dependencies {
    implementation("io.temporal:temporal-sdk:1.40.0")
    // the Worker publishes its metrics for Tempo to read; this matches the SDK's own Micrometer
    implementation("io.micrometer:micrometer-registry-prometheus:1.9.9")
}

java {
    toolchain {
        languageVersion = JavaLanguageVersion.of(21)
    }
}

// shared/ and each Industry folder hold the files the code pane shows; support/ holds what it doesn't
sourceSets {
    main {
        java {
            setSrcDirs(listOf("shared", "ecommerce", "finance", "travel", "support"))
        }
    }
}

// -auxiliaryclass: each tab is one file holding an interface and its implementation, as the code pane shows it
tasks.withType<JavaCompile> {
    options.compilerArgs.addAll(listOf("-Xlint:all,-processing,-serial,-auxiliaryclass", "-Werror"))
}
