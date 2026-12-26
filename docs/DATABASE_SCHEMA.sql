
/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!50503 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;
DROP TABLE IF EXISTS `academic_practical_students`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `academic_practical_students` (
  `id` int NOT NULL AUTO_INCREMENT,
  `practical_id` int NOT NULL,
  `student_id` int NOT NULL,
  `assigned_at` datetime DEFAULT (now()),
  `submitted_at` datetime DEFAULT NULL,
  `evaluated_at` datetime DEFAULT NULL,
  `status` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL,
  `submission_id` int DEFAULT NULL,
  `submission_notes` text COLLATE utf8mb4_unicode_ci,
  `attachment_filename` varchar(200) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `attachment_content_b64` longtext COLLATE utf8mb4_unicode_ci,
  `marks_obtained` float DEFAULT NULL,
  `teacher_feedback` text COLLATE utf8mb4_unicode_ci,
  PRIMARY KEY (`id`),
  KEY `submission_id` (`submission_id`),
  KEY `ix_academic_practical_students_practical_id` (`practical_id`),
  KEY `ix_academic_practical_students_student_id` (`student_id`),
  KEY `ix_academic_practical_students_id` (`id`),
  CONSTRAINT `academic_practical_students_ibfk_1` FOREIGN KEY (`practical_id`) REFERENCES `academic_practicals` (`id`),
  CONSTRAINT `academic_practical_students_ibfk_2` FOREIGN KEY (`student_id`) REFERENCES `users` (`id`),
  CONSTRAINT `academic_practical_students_ibfk_3` FOREIGN KEY (`submission_id`) REFERENCES `submissions` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `academic_practicals`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `academic_practicals` (
  `id` int NOT NULL AUTO_INCREMENT,
  `practical_number` int NOT NULL,
  `title` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `subject_name` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `subject_code` varchar(50) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `semester` varchar(50) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `objectives` text COLLATE utf8mb4_unicode_ci,
  `problem_id` int DEFAULT NULL,
  `start_date` datetime DEFAULT NULL,
  `deadline` datetime DEFAULT NULL,
  `max_marks` float NOT NULL,
  `created_by` int NOT NULL,
  `created_at` datetime DEFAULT (now()),
  `updated_at` datetime DEFAULT (now()),
  `archived_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `problem_id` (`problem_id`),
  KEY `created_by` (`created_by`),
  KEY `ix_academic_practicals_practical_number` (`practical_number`),
  KEY `ix_academic_practicals_id` (`id`),
  KEY `ix_academic_practicals_archived_at` (`archived_at`),
  CONSTRAINT `academic_practicals_ibfk_1` FOREIGN KEY (`problem_id`) REFERENCES `problems` (`id`),
  CONSTRAINT `academic_practicals_ibfk_2` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `alembic_version`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `alembic_version` (
  `version_num` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`version_num`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `assignment_problems`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `assignment_problems` (
  `id` int NOT NULL AUTO_INCREMENT,
  `assignment_id` int NOT NULL,
  `problem_id` int NOT NULL,
  `marks` float NOT NULL,
  PRIMARY KEY (`id`),
  KEY `assignment_id` (`assignment_id`),
  KEY `problem_id` (`problem_id`),
  KEY `ix_assignment_problems_id` (`id`),
  CONSTRAINT `assignment_problems_ibfk_1` FOREIGN KEY (`assignment_id`) REFERENCES `assignments` (`id`),
  CONSTRAINT `assignment_problems_ibfk_2` FOREIGN KEY (`problem_id`) REFERENCES `problems` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `assignment_students`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `assignment_students` (
  `id` int NOT NULL AUTO_INCREMENT,
  `assignment_id` int NOT NULL,
  `student_id` int NOT NULL,
  `assigned_at` datetime DEFAULT (now()),
  `status` varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  PRIMARY KEY (`id`),
  KEY `assignment_id` (`assignment_id`),
  KEY `student_id` (`student_id`),
  KEY `ix_assignment_students_id` (`id`),
  CONSTRAINT `assignment_students_ibfk_1` FOREIGN KEY (`assignment_id`) REFERENCES `assignments` (`id`),
  CONSTRAINT `assignment_students_ibfk_2` FOREIGN KEY (`student_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `assignments`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `assignments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `title` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `created_by` int NOT NULL,
  `start_date` datetime DEFAULT NULL,
  `deadline` datetime DEFAULT NULL,
  `created_at` datetime DEFAULT (now()),
  `allow_copy_paste` tinyint(1) NOT NULL DEFAULT '1',
  `archived_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `created_by` (`created_by`),
  KEY `ix_assignments_id` (`id`),
  KEY `ix_assignments_archived_at` (`archived_at`),
  CONSTRAINT `assignments_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `audit_logs`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `audit_logs` (
  `id` int NOT NULL AUTO_INCREMENT,
  `action` varchar(80) COLLATE utf8mb4_unicode_ci NOT NULL,
  `actor_id` int DEFAULT NULL,
  `actor_role` varchar(20) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `target_id` int DEFAULT NULL,
  `outcome` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'success',
  `ip` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `details_json` text COLLATE utf8mb4_unicode_ci,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_audit_logs_id` (`id`),
  KEY `ix_audit_logs_action` (`action`),
  KEY `ix_audit_logs_actor_id` (`actor_id`),
  KEY `ix_audit_logs_target_id` (`target_id`),
  KEY `ix_audit_logs_created_at` (`created_at`),
  KEY `ix_audit_action_created` (`action`,`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `clan_deletion_jobs`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `clan_deletion_jobs` (
  `id` int NOT NULL AUTO_INCREMENT,
  `course_id` int NOT NULL,
  `clan_name` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `actor_id` int DEFAULT NULL,
  `status` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'pending',
  `current_stage` varchar(80) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'initializing',
  `completed_stages_json` text COLLATE utf8mb4_unicode_ci,
  `backup_id` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `report_export_ref` varchar(200) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `summary_json` text COLLATE utf8mb4_unicode_ci,
  `error_message` text COLLATE utf8mb4_unicode_ci,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `completed_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_clan_deletion_jobs_course_id` (`course_id`),
  KEY `ix_clan_deletion_jobs_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `coding_test_problems`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `coding_test_problems` (
  `id` int NOT NULL AUTO_INCREMENT,
  `coding_test_id` int NOT NULL,
  `problem_id` int NOT NULL,
  `marks` float NOT NULL,
  PRIMARY KEY (`id`),
  KEY `coding_test_id` (`coding_test_id`),
  KEY `problem_id` (`problem_id`),
  KEY `ix_coding_test_problems_id` (`id`),
  CONSTRAINT `coding_test_problems_ibfk_1` FOREIGN KEY (`coding_test_id`) REFERENCES `coding_tests` (`id`),
  CONSTRAINT `coding_test_problems_ibfk_2` FOREIGN KEY (`problem_id`) REFERENCES `problems` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `coding_test_students`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `coding_test_students` (
  `id` int NOT NULL AUTO_INCREMENT,
  `coding_test_id` int NOT NULL,
  `student_id` int NOT NULL,
  `started_at` datetime DEFAULT NULL,
  `submitted_at` datetime DEFAULT NULL,
  `score` float DEFAULT NULL,
  `status` varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  `xp_awarded` tinyint(1) NOT NULL DEFAULT '0',
  `xp_awarded_amount` int NOT NULL DEFAULT '0',
  `xp_awarded_at` datetime DEFAULT NULL,
  `assigned_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `coding_test_id` (`coding_test_id`),
  KEY `student_id` (`student_id`),
  KEY `ix_coding_test_students_id` (`id`),
  CONSTRAINT `coding_test_students_ibfk_1` FOREIGN KEY (`coding_test_id`) REFERENCES `coding_tests` (`id`),
  CONSTRAINT `coding_test_students_ibfk_2` FOREIGN KEY (`student_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `coding_tests`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `coding_tests` (
  `id` int NOT NULL AUTO_INCREMENT,
  `title` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `created_by` int NOT NULL,
  `start_time` datetime DEFAULT NULL,
  `end_time` datetime DEFAULT NULL,
  `duration` int DEFAULT NULL,
  `created_at` datetime DEFAULT (now()),
  `allow_copy_paste` tinyint(1) NOT NULL DEFAULT '0',
  `archived_at` datetime DEFAULT NULL,
  `is_restricted_assignment` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  KEY `created_by` (`created_by`),
  KEY `ix_coding_tests_id` (`id`),
  KEY `ix_coding_tests_archived_at` (`archived_at`),
  CONSTRAINT `coding_tests_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `course_activities`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `course_activities` (
  `id` int NOT NULL AUTO_INCREMENT,
  `course_id` int NOT NULL,
  `activity_type` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `activity_id` int NOT NULL,
  `assigned_by` int DEFAULT NULL,
  `assigned_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `deadline_override` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_course_activity_mapping` (`course_id`,`activity_type`,`activity_id`),
  KEY `assigned_by` (`assigned_by`),
  KEY `ix_course_activities_id` (`id`),
  KEY `ix_course_act_course` (`course_id`),
  KEY `ix_course_act_lookup` (`activity_type`,`activity_id`),
  CONSTRAINT `course_activities_ibfk_1` FOREIGN KEY (`course_id`) REFERENCES `courses` (`id`) ON DELETE CASCADE,
  CONSTRAINT `course_activities_ibfk_2` FOREIGN KEY (`assigned_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `course_memberships`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `course_memberships` (
  `id` int NOT NULL AUTO_INCREMENT,
  `course_id` int NOT NULL,
  `user_id` int NOT NULL,
  `role` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'student',
  `teacher_role` varchar(20) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `enrollment_status` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'active',
  `joined_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `roll_number` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_course_membership_course_user` (`course_id`,`user_id`),
  UNIQUE KEY `uq_course_membership_course_roll` (`course_id`,`roll_number`),
  KEY `ix_course_memberships_id` (`id`),
  KEY `ix_course_mem_course_role_status` (`course_id`,`role`,`enrollment_status`),
  KEY `ix_course_mem_user` (`user_id`),
  KEY `ix_course_mem_course_roll` (`course_id`,`roll_number`),
  CONSTRAINT `course_memberships_ibfk_1` FOREIGN KEY (`course_id`) REFERENCES `courses` (`id`) ON DELETE CASCADE,
  CONSTRAINT `course_memberships_ibfk_2` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `courses`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `courses` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `academic_year` varchar(60) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Custom',
  `department` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'General',
  `division` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `semester` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `batch` varchar(60) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `academic_session` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `join_code` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'active',
  `is_legacy` tinyint(1) NOT NULL DEFAULT '0',
  `created_by` int NOT NULL,
  `owner_id` int NOT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `join_code` (`join_code`),
  UNIQUE KEY `ix_courses_join_code` (`join_code`),
  KEY `created_by` (`created_by`),
  KEY `ix_courses_id` (`id`),
  KEY `ix_courses_status` (`status`),
  KEY `ix_courses_owner` (`owner_id`),
  KEY `ix_courses_dept_year` (`department`,`academic_year`),
  CONSTRAINT `courses_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`),
  CONSTRAINT `courses_ibfk_2` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `leaderboard_season_results`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `leaderboard_season_results` (
  `id` int NOT NULL AUTO_INCREMENT,
  `season_id` int NOT NULL,
  `course_id` int NOT NULL,
  `student_id` int NOT NULL,
  `student_name` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `roll_number` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `rank` int NOT NULL,
  `seasonal_xp` int NOT NULL DEFAULT '0',
  `lifetime_xp` int NOT NULL DEFAULT '0',
  `problems_solved` int NOT NULL DEFAULT '0',
  `tests_completed` int NOT NULL DEFAULT '0',
  `xp_deducted` int NOT NULL DEFAULT '0',
  `recorded_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_season_result_season_student` (`season_id`,`student_id`),
  KEY `student_id` (`student_id`),
  KEY `ix_season_result_course_rank` (`course_id`,`season_id`,`rank`),
  CONSTRAINT `leaderboard_season_results_ibfk_1` FOREIGN KEY (`season_id`) REFERENCES `leaderboard_seasons` (`id`) ON DELETE CASCADE,
  CONSTRAINT `leaderboard_season_results_ibfk_2` FOREIGN KEY (`course_id`) REFERENCES `courses` (`id`) ON DELETE CASCADE,
  CONSTRAINT `leaderboard_season_results_ibfk_3` FOREIGN KEY (`student_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `leaderboard_seasons`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `leaderboard_seasons` (
  `id` int NOT NULL AUTO_INCREMENT,
  `course_id` int NOT NULL,
  `season_number` int NOT NULL,
  `name` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  `start_at` datetime NOT NULL,
  `end_at` datetime NOT NULL,
  `status` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'active',
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `completed_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_leaderboard_season_course_num` (`course_id`,`season_number`),
  KEY `ix_leaderboard_seasons_course_id` (`course_id`),
  KEY `ix_leaderboard_seasons_status` (`status`),
  KEY `ix_leaderboard_season_course_status` (`course_id`,`status`),
  CONSTRAINT `leaderboard_seasons_ibfk_1` FOREIGN KEY (`course_id`) REFERENCES `courses` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `mentor_conversations`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mentor_conversations` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `title` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_mentor_conversations_id` (`id`),
  KEY `ix_mentor_conv_user_updated` (`user_id`,`updated_at`),
  CONSTRAINT `mentor_conversations_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `mentor_messages`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mentor_messages` (
  `id` int NOT NULL AUTO_INCREMENT,
  `conversation_id` int NOT NULL,
  `role` varchar(10) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` mediumtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_mentor_messages_id` (`id`),
  KEY `ix_mentor_msg_conv` (`conversation_id`),
  KEY `ix_mentor_msg_role_time` (`role`,`created_at`),
  CONSTRAINT `mentor_messages_ibfk_1` FOREIGN KEY (`conversation_id`) REFERENCES `mentor_conversations` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `penalty_events`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `penalty_events` (
  `id` int NOT NULL AUTO_INCREMENT,
  `student_penalty_id` int NOT NULL,
  `event_type` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `actor_id` int DEFAULT NULL,
  `detail` text COLLATE utf8mb4_unicode_ci,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `actor_id` (`actor_id`),
  KEY `ix_penalty_events_id` (`id`),
  KEY `ix_penalty_event_penalty` (`student_penalty_id`),
  CONSTRAINT `penalty_events_ibfk_1` FOREIGN KEY (`student_penalty_id`) REFERENCES `student_penalties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `penalty_events_ibfk_2` FOREIGN KEY (`actor_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `penalty_policies`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `penalty_policies` (
  `id` int NOT NULL AUTO_INCREMENT,
  `activity_type` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `activity_id` int NOT NULL,
  `enabled` tinyint(1) NOT NULL DEFAULT '0',
  `grace_minutes` int NOT NULL DEFAULT '0',
  `penalty_percent` float NOT NULL DEFAULT '5',
  `period_hours` float NOT NULL DEFAULT '24',
  `max_penalty_percent` float NOT NULL DEFAULT '25',
  `xp_penalty_per_period` int NOT NULL DEFAULT '0',
  `max_xp_penalty` int NOT NULL DEFAULT '0',
  `missed_xp_penalty` int NOT NULL DEFAULT '0',
  `allow_late_submission` tinyint(1) NOT NULL DEFAULT '1',
  `final_deadline` datetime DEFAULT NULL,
  `updated_by` int DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_penalty_policy_activity` (`activity_type`,`activity_id`),
  KEY `updated_by` (`updated_by`),
  KEY `ix_penalty_policies_id` (`id`),
  CONSTRAINT `penalty_policies_ibfk_1` FOREIGN KEY (`updated_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `problem_datasets`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `problem_datasets` (
  `id` int NOT NULL AUTO_INCREMENT,
  `problem_id` int NOT NULL,
  `filename` varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  `visibility` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `mime_type` varchar(80) COLLATE utf8mb4_unicode_ci NOT NULL,
  `size_bytes` int NOT NULL,
  `content_b64` longtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `created_at` datetime DEFAULT (now()),
  PRIMARY KEY (`id`),
  KEY `ix_problem_datasets_id` (`id`),
  KEY `ix_problem_datasets_problem_id` (`problem_id`),
  CONSTRAINT `problem_datasets_ibfk_1` FOREIGN KEY (`problem_id`) REFERENCES `problems` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `problems`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `problems` (
  `id` int NOT NULL AUTO_INCREMENT,
  `title` varchar(200) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `difficulty` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `topic` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `input_format` text COLLATE utf8mb4_unicode_ci,
  `output_format` text COLLATE utf8mb4_unicode_ci,
  `constraints` text COLLATE utf8mb4_unicode_ci,
  `examples` text COLLATE utf8mb4_unicode_ci,
  `created_by` int NOT NULL,
  `created_at` datetime DEFAULT (now()),
  `updated_at` datetime DEFAULT (now()),
  `environment_id` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'cp',
  `problem_type` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'competitive',
  `evaluation_type` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'exact',
  `evaluation_config` text COLLATE utf8mb4_unicode_ci,
  `resource_overrides` text COLLATE utf8mb4_unicode_ci,
  `starter_files` text COLLATE utf8mb4_unicode_ci,
  `entry_point` varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `max_score` float NOT NULL DEFAULT '10',
  `archived_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `created_by` (`created_by`),
  KEY `ix_problems_id` (`id`),
  KEY `ix_problems_archived_at` (`archived_at`),
  CONSTRAINT `problems_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `proctoring_events`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `proctoring_events` (
  `id` int NOT NULL AUTO_INCREMENT,
  `coding_test_id` int NOT NULL,
  `attempt_id` int NOT NULL,
  `student_id` int NOT NULL,
  `event_type` varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  `detail` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `client_time` datetime DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `student_id` (`student_id`),
  KEY `ix_proctoring_events_id` (`id`),
  KEY `ix_proctoring_test_student` (`coding_test_id`,`student_id`),
  KEY `ix_proctoring_attempt` (`attempt_id`),
  CONSTRAINT `proctoring_events_ibfk_1` FOREIGN KEY (`coding_test_id`) REFERENCES `coding_tests` (`id`),
  CONSTRAINT `proctoring_events_ibfk_2` FOREIGN KEY (`attempt_id`) REFERENCES `coding_test_students` (`id`),
  CONSTRAINT `proctoring_events_ibfk_3` FOREIGN KEY (`student_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `student_penalties`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `student_penalties` (
  `id` int NOT NULL AUTO_INCREMENT,
  `activity_type` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `activity_id` int NOT NULL,
  `student_id` int NOT NULL,
  `policy_id` int DEFAULT NULL,
  `status` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `deadline` datetime DEFAULT NULL,
  `submitted_at` datetime DEFAULT NULL,
  `effective_at` datetime DEFAULT NULL,
  `late_minutes` int NOT NULL DEFAULT '0',
  `periods_late` int NOT NULL DEFAULT '0',
  `penalty_percent` float NOT NULL DEFAULT '0',
  `original_marks` float DEFAULT NULL,
  `penalty_marks` float NOT NULL DEFAULT '0',
  `final_marks` float DEFAULT NULL,
  `max_marks` float DEFAULT NULL,
  `xp_deduction` int NOT NULL DEFAULT '0',
  `excused` tinyint(1) NOT NULL DEFAULT '0',
  `excused_by` int DEFAULT NULL,
  `excused_at` datetime DEFAULT NULL,
  `excuse_reason` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `first_applied_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_student_penalty_activity_student` (`activity_type`,`activity_id`,`student_id`),
  KEY `policy_id` (`policy_id`),
  KEY `excused_by` (`excused_by`),
  KEY `ix_student_penalties_id` (`id`),
  KEY `ix_student_penalty_student` (`student_id`),
  KEY `ix_student_penalty_activity` (`activity_type`,`activity_id`),
  CONSTRAINT `student_penalties_ibfk_1` FOREIGN KEY (`student_id`) REFERENCES `users` (`id`),
  CONSTRAINT `student_penalties_ibfk_2` FOREIGN KEY (`policy_id`) REFERENCES `penalty_policies` (`id`),
  CONSTRAINT `student_penalties_ibfk_3` FOREIGN KEY (`excused_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `submission_results`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `submission_results` (
  `id` int NOT NULL AUTO_INCREMENT,
  `submission_id` int NOT NULL,
  `test_case_id` int NOT NULL,
  `status` varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  `execution_time` float DEFAULT NULL,
  `memory_used` float DEFAULT NULL,
  `actual_output` text COLLATE utf8mb4_unicode_ci,
  `error_message` text COLLATE utf8mb4_unicode_ci,
  PRIMARY KEY (`id`),
  KEY `submission_id` (`submission_id`),
  KEY `test_case_id` (`test_case_id`),
  KEY `ix_submission_results_id` (`id`),
  CONSTRAINT `submission_results_ibfk_1` FOREIGN KEY (`submission_id`) REFERENCES `submissions` (`id`),
  CONSTRAINT `submission_results_ibfk_2` FOREIGN KEY (`test_case_id`) REFERENCES `test_cases` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `submissions`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `submissions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `problem_id` int NOT NULL,
  `code` mediumtext COLLATE utf8mb4_unicode_ci NOT NULL,
  `language` varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  `score` float DEFAULT NULL,
  `execution_time` float DEFAULT NULL,
  `memory_used` float DEFAULT NULL,
  `submitted_at` datetime DEFAULT (now()),
  `submission_type` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `assignment_id` int DEFAULT NULL,
  `coding_test_id` int DEFAULT NULL,
  `passed_count` int NOT NULL DEFAULT '0',
  `total_count` int NOT NULL DEFAULT '0',
  `error_message` text COLLATE utf8mb4_unicode_ci,
  `started_at` datetime DEFAULT NULL,
  `evaluated_at` datetime DEFAULT NULL,
  `attempt_count` int NOT NULL DEFAULT '0',
  `files_json` mediumtext COLLATE utf8mb4_unicode_ci,
  `entry_point` varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `metrics_json` text COLLATE utf8mb4_unicode_ci,
  `practical_id` int DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `problem_id` (`problem_id`),
  KEY `assignment_id` (`assignment_id`),
  KEY `coding_test_id` (`coding_test_id`),
  KEY `ix_submissions_id` (`id`),
  KEY `ix_submissions_user_submitted` (`user_id`,`submitted_at`),
  KEY `ix_submissions_submitted_at` (`submitted_at`),
  CONSTRAINT `submissions_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `submissions_ibfk_2` FOREIGN KEY (`problem_id`) REFERENCES `problems` (`id`),
  CONSTRAINT `submissions_ibfk_3` FOREIGN KEY (`assignment_id`) REFERENCES `assignments` (`id`),
  CONSTRAINT `submissions_ibfk_4` FOREIGN KEY (`coding_test_id`) REFERENCES `coding_tests` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `test_cases`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `test_cases` (
  `id` int NOT NULL AUTO_INCREMENT,
  `problem_id` int NOT NULL,
  `input` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `expected_output` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `is_hidden` tinyint(1) NOT NULL,
  `created_at` datetime DEFAULT (now()),
  PRIMARY KEY (`id`),
  KEY `problem_id` (`problem_id`),
  KEY `ix_test_cases_id` (`id`),
  CONSTRAINT `test_cases_ibfk_1` FOREIGN KEY (`problem_id`) REFERENCES `problems` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `users`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `users` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `email` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `role` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  `password_hash` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `created_at` datetime DEFAULT (now()),
  `invite_token_hash` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `invite_expires_at` datetime DEFAULT NULL,
  `token_version` int NOT NULL DEFAULT '0',
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `deactivated_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_users_email` (`email`),
  KEY `ix_users_id` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

