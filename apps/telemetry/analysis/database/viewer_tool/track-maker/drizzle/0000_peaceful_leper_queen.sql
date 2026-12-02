CREATE TABLE `tracks` (
	`id` text PRIMARY KEY NOT NULL,
	`lot` text NOT NULL,
	`name` text NOT NULL,
	`notes` text DEFAULT '' NOT NULL,
	`gates` text NOT NULL,
	`closed` integer DEFAULT 0 NOT NULL,
	`scale` real NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`revision` integer DEFAULT 1 NOT NULL
);
